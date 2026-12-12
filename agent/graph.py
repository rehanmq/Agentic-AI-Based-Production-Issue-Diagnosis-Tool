import json
import re
from time import sleep
from typing import Any, TypedDict
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.tools import BaseTool
from langgraph.graph import START, END, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import interrupt

from agent.evidence import Observation, now, observe
from agent.models import Offline
from agent.policy import Decision, PLANS, Ranking, Verdict, proofs, timeline, validate

DB = "inspect_postgres_health"
LOG = "search_application_logs"
METRIC = "query_prometheus_metrics"
DEPLOY = "get_recent_deployments"
BOOK = "search_runbooks_rag"


class State(TypedDict, total=False):
    incident: str
    symptom: str
    since: str
    messages: list[BaseMessage]
    evidence: list[Observation]
    round: int
    pending: list[str]
    calls: list[str]
    timeline: list[str]
    ranking: dict
    valid: bool
    decision: dict
    guidance: str
    report: dict


def build(tools: list[BaseTool], model: Offline, saver: Any, limit: int, retry_delay: float = 2) -> Any:
    by_name = {t.name: t for t in tools}

    def triage(s: State) -> dict:
        try:
            evidence = by_name[DEPLOY].invoke({"incident": s["incident"], "since": s["since"]})
        except Exception as exc:
            evidence = [observe("unavailable", now(), tool=DEPLOY, reason=type(exc).__name__)]
        return dict(evidence=evidence, calls=[DEPLOY], round=0, pending=[], guidance="", decision={})

    def route(s: State) -> dict:
        cue = (s["symptom"] + " " + s["guidance"]).lower()
        followup = bool(s["pending"])
        round_no = s["round"] if followup else s["round"] + 1
        if followup:
            names, pending = s["pending"], []
        elif round_no > 1:
            sleep(retry_delay)
            names, pending = [DB, LOG, METRIC, DEPLOY, BOOK], []
        else:
            first = DB if any(k in cue for k in ("pool", "503", "lock")) else (
                METRIC if any(k in cue for k in ("latency", "slow", "504")) else LOG)
            names, pending = [first], [k for k in (DB, LOG, METRIC, BOOK) if k != first]
        context = {"incident": s["incident"], "since": s["since"]}
        lines = [r["data"]["message"] for r in s["evidence"] if r["source"] == "log"]
        trace = re.search(r"\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b", cue)
        log_args = dict(context)
        if trace:
            log_args["trace_id"] = trace.group()
        args = {DB: {}, LOG: log_args, DEPLOY: context, METRIC: {"since": s["since"]},
                BOOK: {"query": " ".join([cue, *lines[:1]])[:800]}}
        calls = [{"name": name, "args": args[name], "id": f"c{round_no}_{name}"} for name in names]
        return dict(messages=[AIMessage(content="", tool_calls=calls)], calls=s["calls"] + names,
                    pending=pending, round=round_no)

    def collect(s: State) -> dict:
        index = {r["id"]: r for r in s["evidence"]}
        for msg in s["messages"]:
            if getattr(msg, "status", None) == "error":
                rows = [observe("unavailable", now(), tool=msg.name, reason="tool failure")]
            else:
                rows = json.loads(msg.content) if isinstance(msg.content, str) else msg.content
            index.update({r["id"]: r for r in rows})
        return {"evidence": list(index.values())}

    def reconstruct(s: State) -> dict:
        facts = s["evidence"]
        selected = model.generate("Select relevant deployment, log, metric and lock IDs in time order.",
                                  {"observations": facts}, timeline(facts))
        return {"timeline": timeline(facts, selected).events}

    def hypothesize(s: State) -> dict:
        possible = proofs(s["evidence"])
        result = model.generate(
            "Infer the most likely cause from raw observations. Rank by confidence. "
            "For each candidate cite exactly one error_fraction metric >= 0.1, one matching "
            "error log, and the following required additional facts. For pool_exhaustion include "
            "one postgres snapshot with blockers and one pool_fraction >= 0.95. For "
            "downstream_timeout include one p99_seconds >= 1. For bad_configuration include "
            "one deployment with invalid TAX_RATE before the error. Choose earliest matching IDs. "
            "Omit unsupported causes. Do not cite runbooks as observations of this incident.",
            {"observations": s["evidence"],
             "symptom": s["symptom"], "operator_context": s["guidance"]}, possible)
        return {"ranking": result.model_dump(), "valid": False}

    def check(s: State) -> dict:
        ranking = Ranking.model_validate(s["ranking"])
        verdict = model.generate("Check whether every citation supports the claim. Flag conflicting evidence. "
                                 "Return the exact IDs supporting the claim.",
            {"ranking": s["ranking"], "observations": s["evidence"]},
            Verdict(supported=bool(ranking.claims), conflicting=len(ranking.claims) > 1,
                    citations=[c for claim in ranking.claims for c in claim.citations]))
        return {"valid": validate(s["evidence"], ranking, verdict, s["since"])}

    def gate(s: State) -> dict:
        raw = interrupt({"question": "Release a written remediation plan?", "ranking": s["ranking"],
                         "can_guide": s["round"] < limit})
        answer = Decision.model_validate(raw)
        return {"decision": answer.model_dump(), "guidance": answer.guidance,
                "valid": answer.action != "guide"}

    def report(s: State) -> dict:
        claims = s["ranking"]["claims"] if s["valid"] else []
        action = s["decision"].get("action") if claims else "inconclusive"
        steps = PLANS[claims[0]["cause"]] if claims and action == "approve" else []
        return {"report": {"incident": s["incident"], "symptom": s["symptom"],
            "outcome": action, "causes": claims, "timeline": s["timeline"], "steps": steps,
            "summary": (f"{s['symptom']} — {claims[0]['cause'].replace('_', ' ')}"
                        if claims else "Insufficient or conflicting evidence. Escalate for manual review."),
            "executed": False, "tool_calls": len(s["calls"]), "rounds": s["round"]}}

    def after_check(s: State) -> str:
        if s["valid"]:
            return "review"
        return "router" if s["round"] < limit else "postmortem"

    def after_gate(s: State) -> str:
        return "router" if s["decision"]["action"] == "guide" and s["round"] < limit else "postmortem"

    graph = StateGraph(State)
    graph.add_node("triage", triage)
    graph.add_node("router", route)
    graph.add_node("tools", ToolNode(tools, handle_tool_errors="Diagnostic source unavailable"))
    graph.add_node("collect", collect)
    graph.add_node("reconstruct", reconstruct)
    graph.add_node("hypotheses", hypothesize)
    graph.add_node("validator", check)
    graph.add_node("review", gate)
    graph.add_node("postmortem", report)
    graph.add_edge(START, "triage")
    graph.add_edge("triage", "router")
    graph.add_edge("router", "tools")
    graph.add_edge("tools", "collect")
    graph.add_conditional_edges("collect", lambda s: "router" if s["pending"] else "reconstruct",
                                ["router", "reconstruct"])
    graph.add_edge("reconstruct", "hypotheses")
    graph.add_edge("hypotheses", "validator")
    graph.add_conditional_edges("validator", after_check, ["review", "router", "postmortem"])
    graph.add_conditional_edges("review", after_gate, ["router", "postmortem"])
    graph.add_edge("postmortem", END)
    return graph.compile(checkpointer=saver)
