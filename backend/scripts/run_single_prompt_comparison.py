"""Run a paired QA comparison using identical frozen Hybrid candidates."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import random
import re
import sys
import time
from pathlib import Path
from unittest.mock import patch

from run_cloud_eval_canary import DEFAULT_DATASET, load

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND.parent / "scripts"))

from measure_agent_runtime import ledger_usage, percentile
from app.agents.agent_service import AgentService
from app.agents.nodes import AgentNodes
from app.agents.session_context import SessionContext
from app.core.config import settings
from app.core.security import AccessContext
from app.services.llm_service import LLMService
from app.services.prompt_injection_guard import get_prompt_injection_guard
from app.services.rag_service import RAGService
from langgraph.checkpoint.memory import MemorySaver


STRONG_QA = (
    "只用提供的片段。先判断问题能否回答。若证据不足，明确说明缺少哪一部分。"
    "保留数字、对象、时间和否定条件。把个人观点明确归给发言者。"
    "每个关键事实紧跟支持它的引用，quote 用实际原句。"
    '例如上下文 ref:retrieval:0 写明「周五上线」，可返回 '
    '{"answer":"项目周五上线 [1]","citations":[{"citation_id":"[1]","quote":"周五上线"}]}。'
)


class FixedEvidence:
    def __init__(self, evidence):
        self.evidence = evidence
        self.retrievals = 0

    async def search_with_multi_retrieval(self, **kwargs):
        self.retrievals += 1
        return [dict(chunk) for chunk in self.evidence]

    async def get_document_chunks(self, *args, **kwargs):
        return []


class ComparisonLLM(LLMService):
    def __init__(self, model, *, fixture, single):
        super().__init__()
        self.model = model
        self.fixture = fixture
        self.single = single
        self.calls = 0

    async def chat(self, messages, **kwargs):
        if self.calls >= (1 if self.single else 4):
            raise RuntimeError("Smoke call limit exceeded")
        self.calls += 1
        if self.fixture:
            if self.single:
                return '{"answer":"现有证据不足以确定。","citations":[]}'
            return "现有证据不足以确定。"
        if self.single:
            messages = [{"role": "system", "content": STRONG_QA}, *messages]
        if self.model.lower().startswith("qwen3-"):
            messages = [*messages[:-1], {
                **messages[-1], "content": messages[-1]["content"] + "\n/no_think",
            }]
        answer = await super().chat(
            messages, **{**kwargs, "model": self.model, "temperature": 0, "max_tokens": 512},
        )
        if isinstance(answer, str) and self.model.lower().startswith("qwen3-"):
            return re.sub(r"^\s*<think>\s*</think>\s*", "", answer, count=1)
        return answer


def cases(dataset, rankings, limit):
    rows = {row["id"]: row for row in load(dataset) if row["unit_type"] == "qa"}
    hybrid = json.loads(rankings.read_text(encoding="utf-8"))["per_record"]["hybrid"]
    selected = []
    meetings = set()
    for item in hybrid:
        meeting = str(item["meeting_id"])
        if meeting in meetings:
            continue
        meetings.add(meeting)
        ids, texts = item["top_ids"][:5], item["top_texts"][:5]
        if len(ids) != len(texts) or not texts:
            raise ValueError(f"Hybrid evidence mismatch for {item['task_id']}")
        accepted = [
            (source, body) for source, body in zip(ids, texts)
            if not get_prompt_injection_guard().check_rules(body).should_block
        ]
        if not accepted:
            raise ValueError(f"No evidence passed the shared input gate for {item['task_id']}")
        evidence = [
            {"chunk_id": index, "chunk_index": index, "document_id": index,
             "meeting_id": int(meeting), "score": 0.8, "chunk_text": body,
             "evidence_id": source}
            for index, (source, body) in enumerate(accepted, start=1)
        ]
        selected.append((rows[item["task_id"]], meeting, evidence))
        if len(selected) == limit:
            break
    if len(selected) != limit:
        raise ValueError("Not enough distinct meetings")
    return selected


async def run_arm(row, evidence, model, *, fixture, single):
    vector = FixedEvidence(evidence)
    llm = ComparisonLLM(model, fixture=fixture, single=single)
    scope = AccessContext(user_id=1, can_write=False)
    question = row["question"]
    start = time.perf_counter()
    answer, citations, error, ledger = "", [], None, None
    manifest = None
    try:
        if single:
            result = await RAGService(vector, llm).ask(question, use_llm=True, access_context=scope)
            answer = result["answer"]
            citations = [item["chunk_id"] for item in result["answer_citations"]]
            if result["degradation"]["applied"]:
                error = ",".join(result["degradation"]["reasons"])
            ledger = llm.last_budget_snapshot
            manifest = llm.last_context_manifest
        else:
            original_route = AgentNodes.route_agent

            async def route_with_shared_evidence(nodes, state):
                routed = await original_route(nodes, state)
                routed["retrieval_required"] = True
                return routed

            with patch.object(AgentNodes, "route_agent", route_with_shared_evidence):
                service = AgentService(llm, vector, enable_human_in_the_loop=False, checkpointer=MemorySaver())
                result = await service.process_query_with_context(
                    question, SessionContext(user_id=1, access_scope=scope.cache_scope()),
                )
            answer = result.answer or ""
            error = result.error or (None if result.success and answer else "missing_qa_answer")
            ledger = result.budget_ledger
            manifest = result.context_manifest
    except Exception as exc:
        error = type(exc).__name__
    finally:
        await llm.aclose()
    seconds = time.perf_counter() - start
    _, usage_source, actual, input_count, output_count = ledger_usage(ledger)
    used_evidence = []
    for item in (manifest or {}).get("included", []):
        ref = item.get("content_ref", "")
        if not ref.startswith("retrieval:"):
            continue
        index = int(ref.rsplit(":", 1)[-1]) - (0 if single else 1)
        used_evidence.append({
            "id": evidence[index]["evidence_id"], "truncated": item.get("truncated", False),
        })
    return {
        "answer": answer, "verified_citation_positions": citations,
        "error": error, "calls": llm.calls, "seconds": round(seconds, 6),
        "retrieval_calls": vector.retrievals,
        "included_evidence": used_evidence,
        "usage_source": usage_source, "input_tokens": input_count if actual else None,
        "output_tokens": output_count if actual else None,
    }


def summarize(rows):
    result = {}
    for arm in ("single", "workflow"):
        records = [row["arms"][arm] for row in rows]
        elapsed = [item["seconds"] for item in records]
        result[arm] = {
            "errors": sum(item["error"] is not None for item in records),
            "calls": sum(item["calls"] for item in records),
            "p50_seconds": percentile(elapsed, 0.5),
            "p95_seconds": percentile(elapsed, 0.95),
            "input_tokens": sum(item["input_tokens"] for item in records)
            if all(item["input_tokens"] is not None for item in records) else None,
            "output_tokens": sum(item["output_tokens"] for item in records)
            if all(item["output_tokens"] is not None for item in records) else None,
        }
    return result


async def compare(args):
    rows, blinded = [], []
    rng = random.Random(20261130)
    settings.RAG_FALLBACK_MODEL = ""
    settings.ENABLE_RERANK = False
    for row, meeting, evidence in cases(args.dataset, args.rankings, args.limit):
        arms = ["single", "workflow"]
        rng.shuffle(arms)
        outputs = {}
        for arm in arms:
            outputs[arm] = await run_arm(
                row, evidence, args.model, fixture=not args.live, single=arm == "single",
            )
        digest = hashlib.sha256(
            json.dumps(evidence, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        rows.append({"id": row["id"], "meeting": meeting, "evidence_sha256": digest,
                     "blind_order": arms, "arms": outputs,
                     "same_visible_evidence": outputs["single"]["included_evidence"]
                     == outputs["workflow"]["included_evidence"]})
        blinded.append({
            "id": row["id"], "question": row["question"], "evidence": evidence,
            "reference": row.get("generation", {}).get("answer"),
            "answers": {key: outputs[arm]["answer"] for key, arm in zip(("A", "B"), arms)},
        })
    return rows, blinded


def score(rows, judgments):
    winners = {item["id"]: item["winner"] for item in judgments}
    if len(winners) != len(judgments) or winners.keys() != {row["id"] for row in rows}:
        raise ValueError("Judgments must cover every pair exactly once")
    counts = {"single": 0, "workflow": 0, "tie": 0}
    for row in rows:
        winner = winners[row["id"]]
        if winner not in {"A", "B", "tie"}:
            raise ValueError("Winner must be A, B, or tie")
        arm = "tie" if winner == "tie" else row["blind_order"][0 if winner == "A" else 1]
        counts[arm] += 1
    meeting_scores = {}
    for row in rows:
        winner = winners[row["id"]]
        winner_is_workflow = winner != "tie" and row["blind_order"][0 if winner == "A" else 1] == "workflow"
        meeting_scores.setdefault(row["meeting"], []).append(int(winner_is_workflow))
    meetings = list(meeting_scores)
    rng = random.Random(20261130)
    samples = []
    for _ in range(2000):
        scores = [value for meeting in rng.choices(meetings, k=len(meetings))
                  for value in meeting_scores[meeting]]
        samples.append(sum(scores) / len(scores))
    return {
        "wins": counts["workflow"], "ties": counts["tie"], "losses": counts["single"],
        "workflow_win_rate": counts["workflow"] / len(rows),
        "meeting_bootstrap_95": [percentile(samples, 0.025), percentile(samples, 0.975)],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--rankings", type=Path, default=BACKEND / "evaluation/reports/meetingmind_real_v1_retrieval_baselines.json")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--limit", type=int, choices=range(1, 6), default=5)
    parser.add_argument("--model", default=settings.LLM_MODEL)
    parser.add_argument("--live", action="store_true", help="Enable provider calls for the smoke run")
    parser.add_argument("--judgments", type=Path, help="Score a prior report with blind judgment JSONL")
    parser.add_argument("--input-price-per-1k", type=float)
    parser.add_argument("--output-price-per-1k", type=float)
    args = parser.parse_args()
    if args.live and not settings.LLM_API_KEY:
        parser.error("Live smoke requires configured model provider access")
    if args.judgments:
        report = json.loads(args.output.read_text(encoding="utf-8"))
        report["quality"] = score(report["pairs"], load(args.judgments))
    else:
        rows, blinded = asyncio.run(compare(args))
        summary = summarize(rows)
        for item in summary.values():
            item["estimated_cost"] = (
                (item["input_tokens"] * args.input_price_per_1k
                 + item["output_tokens"] * args.output_price_per_1k) / 1000
                if all(value is not None for value in (
                    item["input_tokens"], item["output_tokens"],
                    args.input_price_per_1k, args.output_price_per_1k,
                )) else None
            )
        report = {
            "mode": "provider_smoke" if args.live else "fixture_smoke",
            "scope": "frozen within-meeting Hybrid top-5 replay",
            "dataset_sha256": hashlib.sha256(args.dataset.read_bytes()).hexdigest(),
            "rankings_sha256": hashlib.sha256(args.rankings.read_bytes()).hexdigest(),
            "price_per_1k": {"input": args.input_price_per_1k, "output": args.output_price_per_1k},
            "model": args.model, "pairs": rows, "summary": summary, "quality": None,
        }
        args.output.with_suffix(".blind.jsonl").write_text(
            "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in blinded), encoding="utf-8",
        )
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"mode": report["mode"], "summary": report["summary"],
                      "quality": report["quality"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
