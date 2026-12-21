import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import TypeAlias

from parser_agent.config import Settings
from parser_agent.domain.models import Composite
from parser_agent.engine.matchers.atoms import PATTERN_REFERENCE, compile_pattern


@dataclass(frozen=True)
class Ref:
    name: str
    capture: str | None = None


@dataclass(frozen=True)
class Seq:
    children: tuple["Node", ...]


@dataclass(frozen=True)
class Alt:
    children: tuple["Node", ...]


@dataclass(frozen=True)
class Opt:
    child: "Node"


@dataclass(frozen=True)
class Repeat:
    child: "Node"
    minimum: int
    maximum: int


Node: TypeAlias = Ref | Seq | Alt | Opt | Repeat


class PatternParser:
    def __init__(self, pattern: str):
        self.pattern = pattern
        self.position = 0

    def parse(self) -> Node:
        node = self.alternative()
        if self.position != len(self.pattern):
            raise ValueError(f"invalid_tree_dsl:unexpected:{self.pattern[self.position:]!r}")
        return node

    def alternative(self) -> Node:
        children = [self.sequence()]
        while self.position < len(self.pattern) and self.pattern[self.position] == "|":
            self.position += 1
            children.append(self.sequence())
        if len(children) == 1:
            return children[0]
        return Alt(tuple(children))

    def sequence(self) -> Node:
        children = []
        while self.position < len(self.pattern) and self.pattern[self.position] not in ")|":
            children.append(self.term())
        if not children:
            raise ValueError("invalid_tree_dsl:empty_sequence")
        if len(children) == 1:
            return children[0]
        return Seq(tuple(children))

    def term(self) -> Node:
        if self.pattern.startswith("(?:", self.position):
            self.position += 3
            node = self.alternative()
            if self.position >= len(self.pattern) or self.pattern[self.position] != ")":
                raise ValueError("invalid_tree_dsl:unclosed_group")
            self.position += 1
        elif self.pattern[self.position] == "(":
            raise ValueError("invalid_tree_dsl:only_non_capturing_groups")
        elif self.pattern[self.position] == "%":
            match = PATTERN_REFERENCE.match(self.pattern, self.position)
            if match is None:
                raise ValueError(f"invalid_tree_dsl:invalid_reference_at:{self.position}")
            self.position = match.end()
            node = Ref(match.group(1), match.group(2))
        else:
            raise ValueError(
                f"invalid_tree_dsl:raw_lexical_fragment_at:{self.position}; "
                "статический текст запрещён: вынеси его в Literal и ссылайся как %{NAME}"
            )
        return self.quantifier(node)

    def quantifier(self, node: Node) -> Node:
        if self.position >= len(self.pattern):
            return node
        if self.pattern[self.position] == "?":
            self.position += 1
            node = Opt(node)
        elif self.pattern[self.position] == "{":
            match = re.match(r"\{(\d+),(\d+)\}", self.pattern[self.position:])
            if match is None:
                raise ValueError("invalid_tree_dsl:expected_bounded_repetition")
            minimum, maximum = int(match.group(1)), int(match.group(2))
            if maximum < minimum:
                raise ValueError("invalid_tree_dsl:invalid_repetition_range")
            self.position += match.end()
            node = Repeat(node, minimum, maximum)
        if self.position < len(self.pattern) and self.pattern[self.position] in "?{":
            raise ValueError("invalid_tree_dsl:multiple_quantifiers")
        return node


def parse_pattern(pattern: str) -> Node:
    return PatternParser(pattern).parse()


@dataclass(frozen=True)
class Match:
    end: int
    captures: dict
    path: tuple[str, ...]
    spans: tuple[tuple[str, int, int], ...]


@dataclass(frozen=True)
class Failure:
    path: tuple[str, ...]
    offset: int
    name: str
    failed_input: str


class ResourceLimit(Exception):
    pass


# Кэш leaf-сканов: (текст паттерна, источник, offset) -> все концы слайсов, где
# атом fullmatch'ит с этого offset. Результат — чистая функция ключа (текст
# regexa однозначно задаёт семантику), а coverage прогоняет те же строки всеми
# парсерами: в рамках процесса ключи повторяются тысячами.
_ENDS_CACHE: "OrderedDict[tuple, tuple]" = OrderedDict()
_ENDS_LOCK = threading.Lock()
_ENDS_CACHE_LIMIT = 4096
# для длинных источников хэширование ключа и удержание строк дороже выгоды
_ENDS_MAX_SOURCE = 4096


class Executor:
    def __init__(
        self,
        input_value: str,
        components: dict,
        definitions: dict[str, str],
        max_steps: int,
        max_candidates: int,
        max_backtracks: int,
        deadline_seconds: float,
    ):
        self.input = input_value
        self.components = components
        self.definitions = definitions
        self.max_steps = max_steps
        self.max_candidates = max_candidates
        self.max_backtracks = max_backtracks
        self.deadline = time.monotonic() + deadline_seconds
        self.regex_timeout_seconds = deadline_seconds
        self.steps = 0
        self.backtracks = 0
        self.memo = {}
        self.patterns = {}
        self.failures = []

    def tick(self):
        self.steps += 1
        if self.steps > self.max_steps:
            raise ResourceLimit("max_parse_steps")
        if time.monotonic() > self.deadline:
            raise ResourceLimit("parse_deadline")

    def leaf_ends(self, compiled, offset: int) -> tuple:
        # Все концы слайсов self.input от offset, где атомный regex fullmatch'ит.
        # Число попыток сохранено тиками на обоих путях, поэтому учёт шагов и
        # дедлайнов (tick) не меняется: холодный проход тикает, чередуя с
        # fullmatch; тёплый — проигрывает те же тики после чтения кэша.
        # Прерванный ResourceLimit ничего не кэширует, повтор вызова сканирует
        # заново — как до кэша.
        key = (compiled.pattern, self.input, offset)
        with _ENDS_LOCK:
            ends = _ENDS_CACHE.get(key)
            if ends is not None:
                _ENDS_CACHE.move_to_end(key)
        if ends is not None:
            for _ in range(len(self.input) - offset):
                self.tick()
            return ends
        ends = []
        scan_failed = False
        for end in range(offset + 1, len(self.input) + 1):
            self.tick()
            try:
                matched = compiled.fullmatch(self.input[offset:end], timeout=self.regex_timeout_seconds)
            except Exception:
                matched = None
                scan_failed = True
            if matched:
                ends.append(end)
        ends = tuple(ends)
        # в кэш — только детерминированный скан: сбой regex (таймаут) на срезе
        # сделал бы записью артефакт, а не функцию от ключа
        if not scan_failed and len(self.input) <= _ENDS_MAX_SOURCE:
            with _ENDS_LOCK:
                _ENDS_CACHE[key] = ends
                _ENDS_CACHE.move_to_end(key)
                while len(_ENDS_CACHE) > _ENDS_CACHE_LIMIT:
                    _ENDS_CACHE.popitem(last=False)
        return ends

    def deduplicate(self, matches: list[Match]) -> list[Match]:
        unique = {}
        for match in matches:
            key = (
                match.end,
                tuple(sorted(match.captures.items())),
                match.path,
                match.spans,
            )
            unique[key] = match
            if len(unique) > self.max_candidates:
                raise ResourceLimit("max_candidates")
        return list(unique.values())

    def evaluate(self, node: Node, offset: int, path: tuple[str, ...]) -> list[Match]:
        self.tick()
        key = (id(node), offset, path)
        if key in self.memo:
            return self.memo[key]
        if isinstance(node, Ref):
            matches = self.reference(node, offset, path)
        elif isinstance(node, Seq):
            matches = self.sequence(node.children, offset, path)
        elif isinstance(node, Alt):
            matches = []
            for child in node.children:
                matches.extend(self.evaluate(child, offset, path))
            matches = self.deduplicate(matches)
        elif isinstance(node, Opt):
            matches = self.deduplicate([
                Match(offset, {}, path, ()),
                *self.evaluate(node.child, offset, path),
            ])
        else:
            matches = self.repeat(node, offset, path)
        self.memo[key] = matches
        return matches

    def reference(self, node: Ref, offset: int, path: tuple[str, ...]) -> list[Match]:
        name = node.name
        node_path = (*path, name)
        component = self.components.get(name)
        if component is None:
            raise ValueError(f"unknown_dependency:{name}")
        matches = []
        if hasattr(component, "values"):
            for value in component.values:
                if self.input.startswith(value, offset):
                    end = offset + len(value)
                    matches.append(Match(end, {}, node_path, ((name, offset, end),)))
        elif isinstance(component, Composite):
            if name not in self.patterns:
                self.patterns[name] = parse_pattern(component.pattern)
            matches = self.evaluate(self.patterns[name], offset, node_path)
            matches = [Match(
                match.end,
                match.captures,
                match.path,
                (*match.spans, (name, offset, match.end)),
            ) for match in matches]
        else:
            # Compile hoist: сборка regex кэшируется на весь проход, а не на каждую пробу
            # (execute_pattern пересобирал ключ кэша definitions на каждом срезе).
            try:
                compiled = compile_pattern(f"%{{{name}}}", self.definitions)
            except Exception:
                compiled = None
            if compiled is not None:
                for end in self.leaf_ends(compiled, offset):
                    matches.append(Match(end, {}, node_path, ((name, offset, end),)))
        if not matches:
            self.failures.append(Failure(node_path, offset, name, self.input[offset:]))
        if node.capture is not None:
            for match in matches:
                value = self.input[offset:match.end]
                previous = match.captures.get(node.capture)
                if previous is not None and previous != value:
                    raise ValueError(f"capture_collision:{node.capture}:{previous!r}!={value!r}")
                match.captures[node.capture] = value
        return self.deduplicate(matches)

    def sequence(self, children: tuple[Node, ...], offset: int, path: tuple[str, ...]) -> list[Match]:
        matches = [Match(offset, {}, path, ())]
        for child in children:
            following = []
            for match in matches:
                for candidate in self.evaluate(child, match.end, match.path):
                    captures = dict(match.captures)
                    for name, value in candidate.captures.items():
                        previous = captures.get(name)
                        if previous is not None and previous != value:
                            raise ValueError(f"capture_collision:{name}:{previous!r}!={value!r}")
                        captures[name] = value
                    following.append(Match(
                        candidate.end,
                        captures,
                        candidate.path,
                        (*match.spans, *candidate.spans),
                    ))
            matches = self.deduplicate(following)
            if not matches:
                self.backtracks += 1
                if self.backtracks > self.max_backtracks:
                    raise ResourceLimit("max_backtracks")
                return []
        return matches

    def repeat(self, node: Repeat, offset: int, path: tuple[str, ...]) -> list[Match]:
        current = [Match(offset, {}, path, ())]
        result = list(current) if node.minimum == 0 else []
        for count in range(1, node.maximum + 1):
            following = []
            for match in current:
                for candidate in self.evaluate(node.child, match.end, match.path):
                    if candidate.end == match.end:
                        continue
                    captures = dict(match.captures)
                    for name, value in candidate.captures.items():
                        previous = captures.get(name)
                        if previous is not None and previous != value:
                            raise ValueError(f"capture_collision:{name}:{previous!r}!={value!r}")
                        captures[name] = value
                    following.append(Match(
                        candidate.end,
                        captures,
                        candidate.path,
                        (*match.spans, *candidate.spans),
                    ))
            current = self.deduplicate(following)
            if not current:
                break
            if count >= node.minimum:
                result.extend(current)
        return self.deduplicate(result)


def failure_result(name: str, raw: str, failures: list[Failure], error: str = "composite_mismatch") -> dict:
    if not failures:
        failures = [Failure((name,), 0, name, raw)]
    farthest = max(item.offset for item in failures)
    candidates = [item for item in failures if item.offset == farthest]
    unique = {(item.path, item.name, item.failed_input): item for item in candidates}
    best = candidates[0]
    return {
        "ok": False,
        "captures": {},
        "matched": raw[:best.offset],
        "residual": raw[best.offset:],
        "error": error,
        "failing_path": list(best.path),
        "matched_prefix": raw[:best.offset],
        "failed_input": best.failed_input,
        "remaining_input": raw[best.offset:],
        "confidence": "confirmed" if len(unique) == 1 else "candidate",
        "trace": [{
            "path": list(item.path),
            "offset": item.offset,
            "name": item.name,
            "failed_input": item.failed_input,
        } for item in failures],
    }


def _execution_limits(
    max_steps: int | None,
    max_candidates: int | None,
    max_backtracks: int | None,
    deadline_seconds: float | None,
) -> tuple[int, int, int, float]:
    settings = Settings.from_env(require_database=False)
    return (
        settings.max_parse_steps if max_steps is None else max_steps,
        settings.max_parse_candidates if max_candidates is None else max_candidates,
        settings.max_parse_backtracks if max_backtracks is None else max_backtracks,
        settings.regex_timeout_seconds if deadline_seconds is None else deadline_seconds,
    )


def execute_composite(
    name: str,
    raw: str,
    components: dict,
    definitions: dict[str, str],
    max_steps: int | None = None,
    max_candidates: int | None = None,
    max_backtracks: int | None = None,
    deadline_seconds: float | None = None,
    mode: str = "fullmatch",
) -> dict:
    max_steps, max_candidates, max_backtracks, deadline_seconds = _execution_limits(
        max_steps, max_candidates, max_backtracks, deadline_seconds,
    )
    executor = Executor(
        raw,
        components,
        definitions,
        max_steps,
        max_candidates,
        max_backtracks,
        deadline_seconds,
    )
    try:
        matches = executor.evaluate(parse_pattern(components[name].pattern), 0, ())
        if mode in {"probe", "prefix"}:
            probes = executor.deduplicate(matches)
            if mode == "prefix" and probes:
                longest = max(probe.end for probe in probes)
                probes = [probe for probe in probes if probe.end == longest]
            if not probes:
                return failure_result(name, raw, executor.failures)
            if len(probes) != 1:
                return failure_result(name, raw, executor.failures, "ambiguous_probe")
            probe = probes[0]
            if probe.end == 0:
                return failure_result(name, raw, executor.failures, "empty_match")
            return {
                "ok": True,
                "captures": probe.captures,
                "matched": raw[:probe.end],
                "residual": raw[probe.end:],
                "span": [0, probe.end],
                "error": None,
                "trace": [],
            }
        complete = executor.deduplicate([match for match in matches if match.end == len(raw)])
        if complete and raw == "":
            return failure_result(name, raw, executor.failures, "empty_match")
        if not complete:
            if matches:
                farthest = max(match.end for match in matches)
                executor.failures.append(Failure((name,), farthest, name, raw[farthest:]))
            return failure_result(name, raw, executor.failures)
        if len(complete) != 1:
            return failure_result(name, raw, executor.failures, "ambiguous_parse")
        return {
            "ok": True,
            "captures": complete[0].captures,
            "matched": raw,
            "residual": "",
            "error": None,
            "failing_path": [],
            "matched_prefix": raw,
            "failed_input": None,
            "remaining_input": "",
            "confidence": "confirmed",
            "trace": [],
        }
    except ResourceLimit as error:
        return failure_result(name, raw, executor.failures, f"resource_limit:{error}")
    except ValueError as error:
        return failure_result(name, raw, executor.failures, str(error))


def search_composite(
    name: str,
    raw: str,
    components: dict,
    definitions: dict[str, str],
    max_steps: int | None = None,
    max_candidates: int | None = None,
    max_backtracks: int | None = None,
    deadline_seconds: float | None = None,
) -> dict:
    """Левейшее вхождение паттерна в raw (аналог regex.search для атомов)."""
    max_steps, max_candidates, max_backtracks, deadline_seconds = _execution_limits(
        max_steps, max_candidates, max_backtracks, deadline_seconds,
    )
    executor = Executor(
        raw,
        components,
        definitions,
        max_steps,
        max_candidates,
        max_backtracks,
        deadline_seconds,
    )
    try:
        node = parse_pattern(components[name].pattern)
        for offset in range(len(raw)):
            probes = executor.deduplicate([
                match for match in executor.evaluate(node, offset, ()) if match.end > offset
            ])
            if not probes:
                continue
            longest = max(probe.end for probe in probes)
            probes = [probe for probe in probes if probe.end == longest]
            if len(probes) != 1:
                return failure_result(name, raw, executor.failures, "ambiguous_probe")
            probe = probes[0]
            return {
                "ok": True,
                "captures": probe.captures,
                "matched": raw[offset:probe.end],
                "residual": raw[probe.end:],
                "span": [offset, probe.end],
                "error": None,
                "trace": [],
            }
        return failure_result(name, raw, executor.failures, "no_match")
    except ResourceLimit as error:
        return failure_result(name, raw, executor.failures, f"resource_limit:{error}")
    except ValueError as error:
        return failure_result(name, raw, executor.failures, str(error))
