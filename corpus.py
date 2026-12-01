import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time

from agent import make_agent, make_model_metrics, run_observation
import feedback
import grok
import registry_quality
import runtime
from schemas import FieldConstraint, ParserResult, RecordField
import storage


def matching_revisions(raw: str, revisions: list[dict], target: str = "research") -> list[dict]:
    matches = []
    for item in revisions:
        response = storage.get_family(item["family_id"], item["revision"])
        if response["ok"] and response["family"].get("target", "research") != target:
            continue
        if not response["ok"]:
            continue
        family = response["family"]
        record_schema = [RecordField.model_validate(field) for field in family["record_schema"]]
        constraints = [FieldConstraint.model_validate(rule) for rule in family["constraints"]]
        parser_result = runtime.execute_family(family, raw)
        validation = grok.validate_result(
            ParserResult.model_validate(parser_result),
            record_schema,
            constraints,
        )
        quality_issues = registry_quality.extraction_quality_issues(
            family,
            parser_result["captures"],
        )
        if validation["ok"] and not quality_issues:
            matches.append({
                "family_id": item["family_id"],
                "revision": item["revision"],
                "captures": len(parser_result["captures"]),
            })
    return matches


def matching_parsers(raw: str, target: str = "research", dispatch: str = "flat") -> list[dict]:
    if dispatch == "dag":
        import dag_adapter

        return dag_adapter.matching_parsers(raw, allow_partial=True)
    latest = storage.list_families()["families"]
    matches = matching_revisions(raw, latest, target)
    if matches:
        return matches
    latest_ids = {(item["family_id"], item["revision"]) for item in latest}
    history = [
        item for item in storage.list_parser_revisions()
        if (item["family_id"], item["revision"]) not in latest_ids
    ]
    return matching_revisions(raw, history, target)


def ambiguous_family_matches(matches: list[dict]) -> bool:
    return len({match.get("bundle_id", match["family_id"]) for match in matches}) > 1


def append_progress(path: Path, event: dict) -> None:
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({
            "at": datetime.now(timezone.utc).isoformat(),
            **event,
        }, ensure_ascii=False) + "\n")
        stream.flush()


def metrics_delta(before: dict, after: dict) -> dict:
    return {
        key: after[key] - before[key]
        for key in ("model_calls", "input_tokens", "output_tokens", "total_tokens")
    }


def fail_observation(
    progress_path: Path,
    index: int,
    raw: str,
    category: str,
    message: str,
    error: str,
    failures: list[dict],
    observation_metrics: list[dict],
    matches: list[dict] | None = None,
    model_metric: dict | None = None,
    trace_metrics: dict | None = None,
) -> dict:
    saved = feedback.runner_problem(
        agent="parser",
        category=category,
        message=f"{message} Строка {index}.",
        evidence=[raw],
        details={"line": index, "error": error, "matches": matches},
    )
    event = {
        "line": index,
        "status": "failed",
        "category": category,
        "error": error,
        "feedback_id": saved["id"],
        "raw": raw,
    }
    if matches is not None:
        event["matches"] = matches
    if model_metric is not None:
        event["model_metrics"] = model_metric
        observation_event = {
            "line": index,
            "status": "failed",
            "metrics": model_metric,
        }
        if trace_metrics:
            event["trace"] = trace_metrics
            observation_event["trace"] = trace_metrics
        observation_metrics.append(observation_event)
    failure = {
        "line": index,
        "category": category,
        "error": error,
        "feedback_id": saved["id"],
    }
    failures.append(failure)
    event["failure"] = failure
    append_progress(progress_path, event)
    return event


def main() -> None:
    parser = argparse.ArgumentParser(description="Построчное покрытие RAW corpus сохранёнными parser families.")
    parser.add_argument("file", type=Path, help="UTF-8 файл с одной RAW-строкой на строку.")
    parser.add_argument("--dispatch", choices=["flat", "dag"], default="flat")
    parser.add_argument("--reset", action="store_true", help="Удалить текущую RESEARCH_DB и журналы перед запуском.")
    parser.add_argument("--start-line", type=int, help="Начать с указанной исходной строки; предыдущий progress сохраняется.")
    parser.add_argument("--end-line", type=int, help="Обработать только строки с первой по указанную включительно.")
    args = parser.parse_args()

    database = Path(os.getenv("RESEARCH_DB", "research/log_research.db"))
    progress_path = database.with_suffix(".progress.jsonl")
    summary_path = database.with_suffix(".summary.json")
    if args.reset:
        for path in (database, progress_path, summary_path):
            if path.exists():
                path.unlink()
        print(f"RESET database={database} built_in_grok=0", flush=True)

    source_lines = [line for line in args.file.read_text(encoding="utf-8").splitlines() if line.strip()]
    source_total = len(source_lines)
    start_line = args.start_line or 1
    end_line = args.end_line or source_total
    if not 1 <= start_line <= end_line <= source_total:
        parser.error(f"требуется 1 <= start-line <= end-line <= {source_total}")
    lines = source_lines[start_line - 1:end_line]
    total = len(lines)
    print(
        f"START total={total} source_range={start_line}..{end_line} database={database}",
        flush=True,
    )
    prior_researched = 0
    failed_feedback = {}
    if progress_path.exists():
        selected_lines = set(range(start_line, end_line + 1))
        for line in progress_path.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            index = event.get("line")
            if index not in selected_lines:
                continue
            prior_researched += event.get("status") == "researched"
            if event.get("status") == "failed" and event.get("feedback_id"):
                failed_feedback.setdefault(index, []).append(event["feedback_id"])
    agent = make_agent()
    model_metrics = make_model_metrics()
    started = time.monotonic()
    covered = 0
    researched = 0
    observation_metrics = []
    failures = []

    def resolve_line_failures(index: int) -> None:
        feedback_ids = failed_feedback.pop(index, [])
        feedback_ids.extend(
            failure["feedback_id"]
            for failure in failures
            if failure["line"] == index and not failure.get("recovered")
        )
        feedback_ids = list(dict.fromkeys(feedback_ids))
        if not feedback_ids:
            return
        feedback.resolve_recovered(
            feedback_ids,
            f"RAW строки {index} успешно покрывается сохранённым parser при повторной проверке.",
        )
        for failure in failures:
            if failure["line"] == index and failure["feedback_id"] in feedback_ids:
                failure["recovered"] = True

    for offset, raw in enumerate(lines):
        index = start_line + offset
        prefix = f"[{index}/{source_total}]"
        try:
            matches = matching_parsers(raw, dispatch=args.dispatch)
        except Exception as error:
            message = f"{type(error).__name__}: {error}"
            fail_observation(
                progress_path, index, raw, "corpus_dispatch_failed",
                "Не удалось выполнить parser dispatch.", message,
                failures, observation_metrics,
            )
            print(f"{prefix} FAILED {message}", flush=True)
            continue
        if ambiguous_family_matches(matches):
            fail_observation(
                progress_path, index, raw, "ambiguous_family_match",
                "RAW одновременно совпадает с несколькими parser Families.",
                "ambiguous_family_match", failures, observation_metrics, matches=matches,
            )
            print(f"{prefix} FAILED ambiguous_family_match", flush=True)
            continue
        if matches:
            covered += 1
            resolve_line_failures(index)
            match = matches[0]
            print(
                f"{prefix} COVERED {match['family_id']}@{match['revision']} "
                f"matches={len(matches)} captures={match['captures']}",
                flush=True,
            )
            append_progress(progress_path, {
                "line": index,
                "status": "covered",
                "matches": matches,
                "raw": raw,
            })
            continue

        print(f"{prefix} UNCOVERED raw={raw[:180]!r}", flush=True)
        before = {
            (item["family_id"], item["revision"])
            for item in storage.list_parser_revisions()
        }
        diagnosis = None
        if args.dispatch == "dag":
            import dag_adapter

            try:
                diagnosis = dag_adapter.diagnose(raw)
            except Exception as error:
                message = f"{type(error).__name__}: {error}"
                fail_observation(
                    progress_path, index, raw, "parser_diagnosis_failed",
                    "Не удалось диагностировать parser DAG.", message,
                    failures, observation_metrics,
                )
                print(f"{prefix} FAILED {message}", flush=True)
                continue
        model_before = dict(model_metrics)
        trace_metrics = {}
        try:
            response, research_id = run_observation(
                agent,
                raw,
                show_response=False,
                show_tools=True,
                compact_tools=True,
                model_metrics=model_metrics,
                diagnosis=diagnosis,
                trace_context={"line": index, "dispatch": args.dispatch},
                trace_metrics=trace_metrics,
            )
        except Exception as error:
            message = f"{type(error).__name__}: {error}"
            fail_observation(
                progress_path, index, raw, "model_observation_failed",
                "Исследование строки завершилось ошибкой.", message,
                failures, observation_metrics,
                model_metric=metrics_delta(model_before, model_metrics),
                trace_metrics=trace_metrics,
            )
            print(f"{prefix} FAILED {message}", flush=True)
            continue
        researched += 1
        after = {
            (item["family_id"], item["revision"])
            for item in storage.list_parser_revisions()
        }
        new_revisions = sorted(after - before)
        print(
            f"{prefix} RESEARCHED id={research_id} new_revisions={new_revisions} "
            f"essence={response.essence[:220]!r}",
            flush=True,
        )
        observation_metric = metrics_delta(model_before, model_metrics)
        observation_event = {
            "line": index,
            "research_id": research_id,
            "metrics": observation_metric,
        }
        if trace_metrics:
            observation_event["trace"] = trace_metrics
        observation_metrics.append(observation_event)
        append_progress(progress_path, {
            "line": index,
            "status": "researched",
            "research_id": research_id,
            "new_revisions": new_revisions,
            "model_metrics": observation_metric,
            "trace": trace_metrics,
            "raw": raw,
        })

    print(f"VERIFY selected corpus range {start_line}..{end_line}", flush=True)
    uncovered = []
    ambiguous = []
    for offset, raw in enumerate(lines):
        index = start_line + offset
        try:
            matches = matching_parsers(raw, dispatch=args.dispatch)
        except Exception as error:
            fail_observation(
                progress_path, index, raw, "corpus_verification_failed",
                "Не удалось проверить parser dispatch после исследования.",
                f"{type(error).__name__}: {error}", failures, observation_metrics,
            )
            continue
        if ambiguous_family_matches(matches):
            ambiguous.append({"line": index, "matches": matches})
            fail_observation(
                progress_path, index, raw, "ambiguous_family_match",
                "RAW одновременно совпадает с несколькими parser Families.",
                "ambiguous_family_match", failures, observation_metrics, matches=matches,
            )
            continue
        if not matches:
            uncovered.append(index)
            fail_observation(
                progress_path, index, raw, "uncovered_raw",
                "После исследования RAW всё ещё не покрывается ни одной parser Family.",
                "uncovered_raw", failures, observation_metrics,
            )
        else:
            resolve_line_failures(index)
        if index % 100 == 0 or index == end_line:
            print(
                f"VERIFY {index}/{end_line} uncovered={len(uncovered)} ambiguous={len(ambiguous)}",
                flush=True,
            )

    registry_issues = registry_quality.grok_registry_issues()
    if registry_issues:
        feedback.runner_problem(
            agent="parser",
            category="grok_registry_validation_failed",
            message="Сохранённый Grok Registry не прошёл независимый аудит examples и dependencies.",
            recovery="Исправьте metadata через save_grok_pattern при неизменном definition и повторите corpus.",
            details={"issues": registry_issues},
        )
    adapter_issues = []
    if args.dispatch == "dag":
        import dag_adapter

        try:
            _, adapter_issues = dag_adapter.cached_dag_registry()
        except Exception as error:
            adapter_issues = [{"error": f"{type(error).__name__}: {error}"}]
        if adapter_issues:
            feedback.runner_problem(
                agent="parser",
                category="dag_adapter_validation_failed",
                message="Один или несколько parser bundles не прошли DAG adapter validation.",
                recovery="Исправьте указанные bundles; остальные valid bundles были проверены независимо.",
                details={"issues": adapter_issues},
            )

    revisions = storage.list_parser_revisions()
    with storage.db_connect() as connection:
        grok_count = connection.execute("SELECT COUNT(*) FROM grok_patterns").fetchone()[0]
        research_count = connection.execute("SELECT COUNT(*) FROM research_results").fetchone()[0]
        feedback_count = connection.execute("SELECT COUNT(*) FROM feedback").fetchone()[0]
        open_feedback_count = connection.execute(
            "SELECT COUNT(*) FROM feedback WHERE status = 'open'"
        ).fetchone()[0]
        blocking_feedback_count = connection.execute(
            "SELECT COUNT(*) FROM feedback WHERE status = 'open' AND blocking = 1"
        ).fetchone()[0]
    unresolved_failures = [failure for failure in failures if not failure.get("recovered")]
    summary = {
        "file": str(args.file),
        "target": "research",
        "dispatch": args.dispatch,
        "database": str(database),
        "total_lines": total,
        "source_start_line": start_line,
        "source_end_line": end_line,
        "covered_without_model": total - prior_researched - researched,
        "researched_with_model": prior_researched + researched,
        "covered_this_run": covered,
        "researched_this_run": researched,
        "metrics_scope": "current_run",
        "ok": not (
            uncovered
            or ambiguous
            or unresolved_failures
            or registry_issues
            or adapter_issues
            or blocking_feedback_count
        ),
        "uncovered_lines": uncovered,
        "ambiguous_lines": ambiguous,
        "failures": failures,
        "families": len({item["family_id"] for item in revisions}),
        "parser_revisions": len(revisions),
        "grok_patterns": grok_count,
        "research_results": research_count,
        "observation_metrics": observation_metrics,
        "grok_registry_issues": registry_issues,
        "dag_adapter_issues": adapter_issues,
        "feedback": feedback_count,
        "open_feedback": open_feedback_count,
        "blocking_feedback": blocking_feedback_count,
        **model_metrics,
        "duration_seconds": round(time.monotonic() - started, 3),
        "completed_at": datetime.now(timezone.utc).isoformat(),
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    append_progress(progress_path, {"status": "completed", "summary": summary})
    print(f"COMPLETE {json.dumps(summary, ensure_ascii=False)}", flush=True)
    errors = []
    if uncovered or ambiguous or unresolved_failures:
        errors.append(
            f"Corpus dispatch failed: uncovered={uncovered}, ambiguous={ambiguous}, "
            f"failures={unresolved_failures}"
        )
    if registry_issues:
        errors.append(f"Grok Registry validation failed: {registry_issues}")
    if adapter_issues:
        errors.append(f"DAG adapter issues: {adapter_issues}")
    if blocking_feedback_count:
        errors.append(f"Corpus has {blocking_feedback_count} open blocking feedback entries")
    if errors:
        raise RuntimeError("; ".join(errors))


if __name__ == "__main__":
    main()
