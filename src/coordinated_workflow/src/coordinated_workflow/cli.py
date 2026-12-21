"""CLI entrypoint for one explicit coordinated authoring request."""

import argparse
import json
from pathlib import Path

from rule_orchestration import RuleController

from .config import Settings
from .errors import WorkflowStageError
from .models import CoordinatedRequest
from .runner import run_coordinated


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", type=Path, help="JSON CoordinatedRequest with explicit evidence case_id")
    parser.add_argument("--output-dir", type=Path, help="Override COORDINATED_WORKFLOW_OUTPUT_DIR")
    args = parser.parse_args()
    settings = Settings()
    if args.output_dir is not None:
        settings = settings.model_copy(update={"output_dir": str(args.output_dir)})
    request = CoordinatedRequest.model_validate_json(args.request.read_text(encoding="utf-8"))

    try:
        result = run_coordinated(request, settings=settings)
        report = result.report()
        run_dir = Path(settings.output_dir) / result.run_id
        _write(run_dir / "bundle.json", RuleController.dumps(result.candidate.bundle) + "\n")
        _write(run_dir / "formula.xp", result.formula + "\n")
        _write(run_dir / "summary.json", json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n")
        report["artifacts"] = {
            "bundle": str(run_dir / "bundle.json"),
            "formula": str(run_dir / "formula.xp"),
            "summary": str(run_dir / "summary.json"),
        }
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        if not result.ok:
            raise SystemExit(1)
    except WorkflowStageError as error:
        report = error.report()
        run_dir = Path(settings.output_dir) / error.run_id
        _write(run_dir / "summary.json", json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n")
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
