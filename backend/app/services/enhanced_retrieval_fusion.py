"""正式 RAG 主链的 BM25 + Dense 加权融合与重排序。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
import os

from app.evaluation.retrieval_policy import RetrievalPolicy, load_policy, weighted_fusion

from app.core import tracing
from app.core.config import settings
from app.core.logger import app_logger
from app.core.security import AccessContext


class EnhancedMultiRetrievalFusion:
    """保留原类名以兼容调用方；实现仅包含已评测的策略 A。"""

    def __init__(self, strategy: str = "A"):
        if strategy != "A":
            raise ValueError("正式检索链仅支持策略 A：BM25 + Dense + Reranker")
        self.strategy = "A"
        self.rerank_top_n = settings.RERANK_TOP_N
        self.bm25_weight = settings.BM25_WEIGHT
        self.vector_weight = settings.VECTOR_WEIGHT
        # Explicit operator configuration only; never accept a policy path from a request.
        policy_path = os.environ.get("MEETINGMIND_RETRIEVAL_POLICY_FILE")
        if policy_path:
            policy = load_policy(policy_path)  # Invalid configuration fails closed at startup.
            self.bm25_weight = policy.bm25_weight
            self.vector_weight = policy.vector_weight

        from app.services.bm25_retriever import get_bm25_retriever
        self.bm25_retriever = get_bm25_retriever()

    @property
    def reranker(self):
        from app.services.reranker import get_reranker

        return get_reranker()

    def _weighted_fusion(
        self,
        bm25_results: List[Dict[str, Any]],
        dense_results: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        ranked = weighted_fusion(
            bm25_results, dense_results, RetrievalPolicy(self.bm25_weight, self.vector_weight),
        )
        distinct = {}
        for candidate in ranked:
            text = " ".join(candidate["chunk_text"].split()).casefold()
            if text and candidate["score"] > 0:
                distinct.setdefault(text, candidate)
        return list(distinct.values())

    async def retrieve(
        self,
        query: str,
        bm25_results: Optional[List[Dict[str, Any]]] = None,
        dense_results: Optional[List[Dict[str, Any]]] = None,
        top_k: int = 10,
        access_context: Optional[AccessContext] = None,
    ) -> List[Dict[str, Any]]:
        if bm25_results is None:
            bm25_results = await self.bm25_retriever.search(
                query,
                top_k=top_k * 2,
                access_context=access_context,
            )
        candidates = self._weighted_fusion(bm25_results, dense_results or [])
        results = await self.rerank_candidates(query, candidates, top_k)
        app_logger.debug(
            "[RetrievalFusion] BM25=%s Dense=%s Final=%s",
            len(bm25_results),
            len(dense_results or []),
            len(results),
        )
        return results

    @tracing.traced("retrieval.rerank")
    async def rerank_candidates(
        self,
        query: str,
        candidates: List[Dict[str, Any]],
        top_k: int = 5,
    ) -> List[Dict[str, Any]]:
        pool = candidates[:max(top_k, self.rerank_top_n)]
        if not pool:
            return []
        return await self.reranker.arerank(query, pool, top_n=top_k)

    def get_strategy(self) -> str:
        return self.strategy


_enhanced_fusion: Optional[EnhancedMultiRetrievalFusion] = None


def get_enhanced_retrieval_fusion(strategy: str = "A") -> EnhancedMultiRetrievalFusion:
    global _enhanced_fusion
    if strategy != "A":
        raise ValueError("正式检索链仅支持策略 A")
    if _enhanced_fusion is None:
        _enhanced_fusion = EnhancedMultiRetrievalFusion()
    return _enhanced_fusion


def create_enhanced_retrieval_fusion(strategy: str = "A") -> EnhancedMultiRetrievalFusion:
    return EnhancedMultiRetrievalFusion(strategy=strategy)
