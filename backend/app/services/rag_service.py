"""RAG 服务：方案 A（PostgreSQL BM25 + Milvus Dense + Reranker）。"""
import asyncio
import re
import time
from hashlib import sha256
from typing import Any, Awaitable, Callable, List, Optional, Dict
from uuid import uuid4
from openai import APITimeoutError, RateLimitError
from pydantic import ValidationError
from app.services.vector_search_service import VectorSearchService
from app.services.llm_service import LLMService
from app.services.enhanced_retrieval_fusion import get_enhanced_retrieval_fusion
from app.core import tracing
from app.core.logger import app_logger
from app.core.config import settings
from app.schemas.rag import Citation, CitationAnchor, ModelRAGAnswer, RAGResult
from app.services.token_budget_ledger import (
    TokenBudgetExceeded, TokenBudgetLedger, activate_token_budget_ledger,
)


_PUNCTUATION = str.maketrans("，。！？；：、（）“”‘’", ",.!?;:,()\042\042''")


def _unique_start(text: str, quote: str) -> int:
    start = text.find(quote)
    return start if start >= 0 and text.find(quote, start + 1) < 0 else -1


def _citation_anchor(text: str, quote: str, *, truncated: bool) -> CitationAnchor:
    digest = sha256(text.encode("utf-8")).hexdigest()
    if not truncated:
        start = _unique_start(text, quote)
        if start >= 0:
            return CitationAnchor(status="exact", text_sha256=digest, start=start, end=start + len(quote))

        positions = [index for index, char in enumerate(text) if not char.isspace()]
        normalized_text = "".join(text[index] for index in positions).translate(_PUNCTUATION)
        normalized_quote = "".join(quote.split()).translate(_PUNCTUATION)
        start = _unique_start(normalized_text, normalized_quote) if normalized_quote else -1
        if start >= 0:
            return CitationAnchor(
                status="normalized", text_sha256=digest,
                start=positions[start], end=positions[start + len(normalized_quote) - 1] + 1,
            )
    return CitationAnchor(status="paragraph", text_sha256=digest)


class RAGService:
    """RAG 服务类，整合检索与生成"""

    def __init__(self, vector_service: VectorSearchService, llm_service: LLMService = None):
        self.vector_service = vector_service
        self.llm_service = llm_service or LLMService()

    def _retrieval_mode(self) -> str:
        """将底层布尔能力标记转换为稳定的 API 字符串。"""
        if getattr(self.vector_service, "use_milvus", False):
            return "milvus"
        if getattr(self.vector_service, "use_pgvector", False):
            return "pgvector"
        return "lightweight"

    @staticmethod
    def _answer_references(answer: str) -> list[str]:
        return list(dict.fromkeys(re.findall(r"\[[0-9]+\]", answer)))

    async def _generate_checked(self, question, chunks, citations, model, cache_scope):
        def cacheable(raw_answer, manifest):
            try:
                result = self._check_answer(raw_answer, manifest, chunks, citations)
            except ValidationError:
                return False
            return bool(result and result[2]) and all(
                anchor.status in {"exact", "normalized"} for anchor in result[2].values()
            )

        raw_answer, manifest = await self.llm_service.generate_answer(
            question=question, context=chunks, model=model, structured=True,
            **({"response_cache_scope": cache_scope, "validate_cached_response": cacheable}
               if cache_scope else {}),
        )
        return self._check_answer(raw_answer, manifest, chunks, citations)

    def _check_answer(self, raw_answer, manifest, chunks, citations):
        included = {item["content_ref"]: item for item in manifest.get("included", [])}
        allowed = {
            item["citation_id"]: index for index, item in enumerate(citations)
            if f"retrieval:{index}" in included
        }
        generated = ModelRAGAnswer.model_validate_json(raw_answer)
        references = self._answer_references(generated.answer)
        quotes = {item.citation_id: item.quote for item in generated.citations}
        if (
            len(quotes) != len(generated.citations)
            or set(quotes) != set(references)
            or not set(references).issubset(allowed)
        ):
            return None

        anchors = {}
        for reference in references:
            index = allowed[reference]
            anchors[reference] = _citation_anchor(
                chunks[index], quotes[reference],
                truncated=included[f"retrieval:{index}"].get("truncated", True),
            )
        return generated.answer, references, anchors

    async def _generate_with_fallback(self, question, chunks, citations, reasons, actions, cache_scope):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + settings.RAG_GENERATION_TIMEOUT_SECONDS
        primary = settings.LLM_MODEL
        fallback = settings.RAG_FALLBACK_MODEL.strip()
        models = [primary, fallback] if fallback and fallback != primary else [primary]
        ledger = TokenBudgetLedger.from_settings(f"rag_{uuid4().hex}")
        with activate_token_budget_ledger(ledger):
            for index, model in enumerate(models):
                remaining = deadline - loop.time()
                if remaining <= 0:
                    break
                limit = min(remaining, settings.RAG_PRIMARY_TIMEOUT_SECONDS) if index == 0 else remaining
                if index:
                    actions.append("attempted_fallback_model")
                try:
                    async with asyncio.timeout(limit):
                        result = await self._generate_checked(
                            question, chunks, citations, model, cache_scope if index == 0 else None,
                        )
                    if result is not None:
                        if index:
                            actions.append("used_fallback_model")
                        tracing.annotate(**{"meetingmind.generation_path": "fallback" if index else "primary"})
                        return result
                    reasons.append("invalid_answer_citations")
                except ValidationError:
                    reasons.append("invalid_answer_citations")
                except (TimeoutError, APITimeoutError):
                    reasons.append("llm_generation_timeout")
                except RateLimitError:
                    reasons.append("llm_rate_limited")
                except TokenBudgetExceeded:
                    reasons.append("llm_budget_exceeded")
                    break
                except Exception as error:
                    app_logger.warning("RAG generation failed: {}", type(error).__name__)
                    reasons.append("llm_generation_failed")
        tracing.annotate(**{"meetingmind.generation_path": "retrieval_excerpts"})
        return None

    @staticmethod
    def _build_citations(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """从最终排序后的片段生成稳定、可追溯的引用。"""
        citations = []
        for index, result in enumerate(results, start=1):
            chunk_id = result.get("chunk_id") or result.get("id")
            document_id = result.get("document_id")
            meeting_id = result.get("meeting_id")
            source_id = chunk_id if chunk_id is not None else document_id
            content = result.get("chunk_text") or result.get("content") or ""
            citation = Citation(
                citation_id=f"[{index}]",
                source_id=str(source_id if source_id is not None else f"rank-{index}"),
                source_type="meeting_chunk" if meeting_id is not None else "document_chunk",
                chunk_id=chunk_id,
                document_id=document_id,
                meeting_id=meeting_id,
                chunk_index=result.get("chunk_index"),
                speaker=result.get("speaker_name") or result.get("speaker"),
                time_offset=result.get("time_offset"),
                score=float(result.get("score", result.get("similarity", 0.0)) or 0.0),
                retrieval_sources=sorted(result.get("sources", [])),
                text_excerpt=str(content)[:240],
            )
            citations.append(citation.model_dump())
        return citations

    @tracing.traced("rag.ask")
    async def ask(
        self,
        question: str,
        top_k: int = 5,
        meeting_id: Optional[int] = None,
        department: Optional[str] = None,
        similarity_threshold: float = 0.0,
        use_llm: bool = True,
        access_context: Optional[Any] = None,
        on_progress: Callable[[str], Awaitable[None]] | None = None,
    ) -> Dict:
        """
        RAG 问答：BM25 + Dense 多路召回、融合和 Reranker 精排。

        检索流程：
        1. Dense 与 PostgreSQL BM25 顺序召回（当前实现尚未并行化）
        2. 加权融合
        3. BGE Reranker 精排

        Args:
            question: 用户问题
            top_k: 检索返回数量
            meeting_id: 指定会议ID（可选）
            department: 指定部门（可选）
            similarity_threshold: 相似度阈值
            use_llm: 是否使用 LLM 生成回答

        Returns:
            包含 answer、chunks、mode 等信息的字典
        """
        started_at = time.perf_counter()
        degradation_reasons: List[str] = []
        degradation_actions: List[str] = []

        # 方案 A：单一查询走 PostgreSQL BM25 + Milvus dense，统一融合后由 Reranker 精排。
        search_queries = [question]
        candidate_top_k = max(top_k, settings.RERANK_TOP_N) if settings.ENABLE_RERANK else top_k
        merged_results = await self.vector_service.search_with_multi_retrieval(
            query_text=question,
            top_k=candidate_top_k,
            meeting_id=meeting_id,
            department=department,
            similarity_threshold=similarity_threshold,
            enable_rerank=False,
            access_context=access_context,
        )
        retrieval_stage_metrics = dict(
            getattr(self.vector_service, "last_retrieval_trace", {}) or {}
        )
        
        if settings.ENABLE_RERANK and merged_results:
            rerank_started_at = time.perf_counter()
            fusion = get_enhanced_retrieval_fusion(strategy="A")
            merged_results = await fusion.rerank_candidates(question, merged_results, top_k=top_k)
            retrieval_stage_metrics["rerank_latency_ms"] = (
                time.perf_counter() - rerank_started_at
            ) * 1000

        retrieval_latency_ms = (time.perf_counter() - started_at) * 1000

        # 4. 提取文本片段
        merged_results = [r for r in merged_results if r.get("chunk_text") or r.get("content")]
        chunks = [r.get("chunk_text") or r["content"] for r in merged_results]
        citations = self._build_citations(merged_results)

        # 5. 如果没有检索到结果
        if not chunks:
            degradation_reasons.append("no_retrieval_results")
            degradation_actions.append("returned_knowledge_base_miss_message")
            result = {
                "answer": "抱歉，我在知识库中没有找到与您问题相关的内容。",
                "chunks": [],
                "citations": [],
                "count": 0,
                "mode": self._retrieval_mode(),
                "query_type": "standard",
                "original_query": question,
                "rewritten_query": search_queries,
                "expanded_query_count": 1,
                "retrieval_strategy": "A",
                "retrieval_sources": [],
                "retrieval_stage_metrics": retrieval_stage_metrics,
                "retrieval_latency_ms": retrieval_latency_ms,
                "generation_latency_ms": 0.0,
                "total_latency_ms": (time.perf_counter() - started_at) * 1000,
                "degradation": {
                    "applied": True,
                    "reasons": degradation_reasons,
                    "actions": degradation_actions,
                },
                "provenance": {"citation_count": 0, "access_control_applied": access_context is not None},
            }
            return RAGResult.model_validate(result).model_dump()

        # 6. LLM 生成回答
        generation_started_at = time.perf_counter()
        references = [item["citation_id"] for item in citations[:3]]
        anchors = {}
        generated = None
        if use_llm:
            cache_scope = None
            if getattr(access_context, "user_id", None) is not None:
                cache_scope = {
                    "access": access_context.cache_scope(),
                    "evidence": [
                        [item["source_type"], item["document_id"], item["meeting_id"], item["chunk_id"],
                         sha256(chunk.encode("utf-8")).hexdigest()]
                        for item, chunk in zip(citations, chunks)
                    ],
                }
            if on_progress:
                await on_progress("generating")
            generated = await self._generate_with_fallback(
                question, chunks, citations, degradation_reasons, degradation_actions, cache_scope,
            )
        if generated is not None:
            answer, references, anchors = generated
        else:
            prefix = "以下是检索到的相关内容："
            if use_llm:
                degradation_actions.append("returned_ranked_retrieval_excerpts")
                prefix = "未能生成可核验的回答。以下是检索到的相关片段："
            answer = prefix + "\n\n" + "\n\n".join(
                f"{item['citation_id']} {chunk}" for item, chunk in zip(citations[:3], chunks[:3])
            )
        citations_by_id = {item["citation_id"]: item for item in citations}
        generation_latency_ms = (time.perf_counter() - generation_started_at) * 1000

        result = {
            "answer": answer,
            "chunks": merged_results,
            "citations": citations,
            "answer_citations": [
                {**citations_by_id[reference], "anchor": anchors.get(reference)}
                for reference in references
            ],
            "count": len(merged_results),
            "mode": self._retrieval_mode(),
            "query_type": "standard",
            "original_query": question,
            "rewritten_query": search_queries,
            "expanded_query_count": 1,
            "retrieval_strategy": "A",
            "retrieval_sources": sorted({source for r in merged_results for source in r.get("sources", [])}),
            "retrieval_stage_metrics": retrieval_stage_metrics,
            "retrieval_latency_ms": retrieval_latency_ms,
            "generation_latency_ms": generation_latency_ms,
            "total_latency_ms": (time.perf_counter() - started_at) * 1000,
            "degradation": {
                "applied": bool(degradation_reasons),
                "reasons": degradation_reasons,
                "actions": degradation_actions,
            },
            "provenance": {
                "citation_count": len(citations),
                "access_control_applied": access_context is not None,
                "llm_response_cache_hit": bool(
                    generated is not None and getattr(self.llm_service, "last_rag_cache_hit", False) is True
                ),
            },
        }

        return RAGResult.model_validate(result).model_dump()
    
