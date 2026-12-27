import json
import os
from functools import lru_cache
from pathlib import Path

from parser_agent.services.runtime import runtime as registry_storage
from parser_agent.engine import build_snapshot, enrich_record_schemas, execute_parser
from parser_agent.domain import Atom, CaptureCondition, Composite, EvidenceCase, FieldSpec, Literal, ParserDefinition, RegistrySnapshot, SourceRef, make_layer


CORPUS = Path(__file__).resolve().parents[4] / "test_data" / "artifact_cisco_firewall.log"


def atom(name: str, pattern: str, positive: str | list[str], negative: str | list[str]) -> Atom:
    descriptions = {
        "SYSLOG_PRI": "Syslog priority in range 0..191",
        "SYSLOG_MONTH": "Three-letter month abbreviation",
        "SYSLOG_DAY": "Day of month",
        "SYSLOG_YEAR": "Four-digit year",
        "SYSLOG_TIME": "Time as HH:MM:SS",
        "HOST_TOKEN": "Hostname or host address without whitespace",
        "ASA_APP": "ASA or PIX application marker",
        "WORD_TOKEN": "Single non-whitespace token",
        "INT_TOKEN": "Unsigned decimal integer",
        "IP_TOKEN": "IPv4 address with octets in range 0..255",
        "IFACE_TOKEN": "Interface name without slash or colon",
        "HEX_TOKEN": "Hexadecimal value with 0x prefix",
        "QUOTED_TOKEN": "Text without double quotes",
        "REMAINDER": "Remaining payload after the envelope",
    }
    return Atom(
        name=name,
        pattern=pattern,
        description=descriptions.get(name, name.replace("_", " ").lower()),
        positive_examples=[positive] if isinstance(positive, str) else positive,
        negative_examples=[negative] if isinstance(negative, str) else negative,
    )


def composite(name: str, pattern: str, positive: str, negative: str = "not a payload") -> Composite:
    descriptions = {
        "HIT_STAMPS": "Two hexadecimal hit stamps in square brackets",
        "SYSLOG_RFC3164": "Syslog header with priority, timestamp, optional host and ASA payload",
        "SYSLOG_NOYEAR_TAG": "Syslog header without year, host, application tag and KV payload",
        "ASA_106023_PORTS": "ASA/PIX 106023 deny with interface, IP and port endpoints",
        "ASA_106023_ICMP": "ASA/PIX 106023 ICMP deny with type and code",
        "ASA_106023_NUMBERED": "ASA/PIX 106023 deny with numeric protocol and no ports",
        "ASA_106100_ACCESS_LIST": "ASA/PIX 106100 access-list deny with first-hit or interval tail",
    }
    return Composite(
        name=name,
        pattern=pattern,
        description=descriptions.get(name, name.replace("_", " ").lower()),
        positive_examples=[positive],
        negative_examples=[negative],
    )


def body(raw: str) -> str:
    return raw[raw.index("%"):]


def cisco_atoms() -> list[Atom]:
    return [
        atom("SYSLOG_PRI", r"^(?:19[01]|1[0-8]\d|[1-9]?\d)$", ["0", "132", "191"], ["192", "999", "abc"]),
        atom("SYSLOG_MONTH", r"[A-Z][a-z]{2}", "Feb", "FEB"),
        atom("SYSLOG_DAY", r"\d{1,2}", "12", "day"),
        atom("SYSLOG_YEAR", r"\d{4}", "2023", "23"),
        atom("SYSLOG_TIME", r"\d{2}:\d{2}:\d{2}", "13:00:30", "13:00"),
        atom("HOST_TOKEN", r"[A-Za-z0-9_.:/#-]+", "10.11.200.67", "has space"),
        atom("WORD_TOKEN", r"\S+", "tcp", ""),
        atom("INT_TOKEN", r"\d+", "42", "number"),
        atom("IP_TOKEN", r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}", "10.0.0.1", "not-ip"),
        atom("IFACE_TOKEN", r"[^\s:/]+", "INSIDE", "bad/iface"),
        atom("HEX_TOKEN", r"0x[0-9A-Fa-f]+", "0x0", "0xzz"),
        atom("QUOTED_TOKEN", r"[^\"]+", "OUTSIDE_ACL", '"quoted"'),
        atom("REMAINDER", r".+", "%ASA-4-106023: Deny", ""),
    ]


def cisco_composites(raws: list[str]) -> list[Composite]:
    first = raws[0]
    port = next(raw for raw in raws if "Deny tcp src" in raw)
    icmp = next(raw for raw in raws if "Deny icmp src" in raw)
    numbered = next(raw for raw in raws if "Deny protocol 47" in raw)
    kv = next(raw for raw in raws if "IPSSI:" in raw)
    return [
        composite(
            "HIT_STAMPS",
            "%{SP}%{LBRACKET}%{HEX_TOKEN:hit_first_hex}%{COMMA}%{SP}?%{HEX_TOKEN:hit_last_hex}%{RBRACKET}",
            " [0x0, 0x0]",
            " [bad]",
        ),
        composite(
            "SYSLOG_RFC3164",
            "%{LT}%{SYSLOG_PRI:pri}%{GT}%{SYSLOG_MONTH:ts_month}%{SP}%{SYSLOG_DAY:ts_day}%{SP}%{SYSLOG_YEAR:ts_year}%{SP}%{SYSLOG_TIME:ts_time}%{SP}?(?:%{HOST_TOKEN:host}%{SP})?%{COLON}%{SP}%{REMAINDER:asa_msg}",
            first,
            "not syslog",
        ),
        composite(
            "SYSLOG_NOYEAR_TAG",
            "%{LT}%{SYSLOG_PRI:pri}%{GT}%{SYSLOG_MONTH:ts_month}%{SP}%{SYSLOG_DAY:ts_day}%{SP}%{SYSLOG_TIME:ts_time}%{SP}%{HOST_TOKEN:host}%{SP}%{HOST_TOKEN:app}%{COLON}%{SP}%{REMAINDER:kv_body}",
            kv,
            first,
        ),
        composite(
            "ASA_106023_PORTS",
            "%{PERCENT}%{ASA_APP:app}%{DASH}%{INT_TOKEN:asa_severity}%{DASH}%{MSG_ID_106023:asa_msg_id}%{COLON}%{SP}%{DENY}%{SP}%{WORD_TOKEN:protocol}%{SP}%{SRC}%{SP}%{IFACE_TOKEN:src_if}%{COLON}%{IP_TOKEN:src_ip}%{SLASH}%{INT_TOKEN:src_port}%{SP}%{DST}%{SP}%{IFACE_TOKEN:dst_if}%{COLON}%{IP_TOKEN:dst_ip}%{SLASH}%{INT_TOKEN:dst_port}%{SP}%{BY}%{SP}%{ACCESS_GROUP}%{SP}%{DQUOTE}%{QUOTED_TOKEN:acl_name}%{DQUOTE}(?:%{HIT_STAMPS})?",
            body(port),
            body(icmp),
        ),
        composite(
            "ASA_106023_ICMP",
            "%{PERCENT}%{ASA_APP:app}%{DASH}%{INT_TOKEN:asa_severity}%{DASH}%{MSG_ID_106023:asa_msg_id}%{COLON}%{SP}%{DENY}%{SP}%{WORD_TOKEN:protocol}%{SP}%{SRC}%{SP}%{IFACE_TOKEN:src_if}%{COLON}%{IP_TOKEN:src_ip}%{SP}%{DST}%{SP}%{IFACE_TOKEN:dst_if}%{COLON}%{IP_TOKEN:dst_ip}%{SP}%{LPAREN}%{TYPE_KW}%{SP}%{INT_TOKEN:icmp_type}%{COMMA}%{SP}?%{CODE_KW}%{SP}%{INT_TOKEN:icmp_code}%{RPAREN}%{SP}%{BY}%{SP}%{ACCESS_GROUP}%{SP}%{DQUOTE}%{QUOTED_TOKEN:acl_name}%{DQUOTE}(?:%{HIT_STAMPS})?",
            body(icmp),
            body(port),
        ),
        composite(
            "ASA_106023_NUMBERED",
            "%{PERCENT}%{ASA_APP:app}%{DASH}%{INT_TOKEN:asa_severity}%{DASH}%{MSG_ID_106023:asa_msg_id}%{COLON}%{SP}%{DENY}%{SP}%{PROTOCOL_KW}%{SP}%{INT_TOKEN:protocol}%{SP}%{SRC}%{SP}%{IFACE_TOKEN:src_if}%{COLON}%{IP_TOKEN:src_ip}%{SP}%{DST}%{SP}%{IFACE_TOKEN:dst_if}%{COLON}%{IP_TOKEN:dst_ip}%{SP}%{BY}%{SP}%{ACCESS_GROUP}%{SP}%{DQUOTE}%{QUOTED_TOKEN:acl_name}%{DQUOTE}(?:%{HIT_STAMPS})?",
            body(numbered),
            body(icmp),
        ),
        composite(
            "ASA_106100_ACCESS_LIST",
            "%{PERCENT}%{ASA_APP:app}%{DASH}%{INT_TOKEN:asa_severity}%{DASH}%{MSG_ID_106100:asa_msg_id}%{COLON}%{SP}%{ACCESS_LIST}%{SP}%{WORD_TOKEN:acl_name}%{SP}%{DENIED}%{SP}%{WORD_TOKEN:protocol}%{SP}%{IFACE_TOKEN:src_if}%{SLASH}%{IP_TOKEN:src_ip}%{LPAREN}%{INT_TOKEN:src_port}%{RPAREN}%{SP}%{ARROW}%{SP}%{IFACE_TOKEN:dst_if}%{SLASH}%{IP_TOKEN:dst_ip}%{LPAREN}%{INT_TOKEN:dst_port}%{RPAREN}%{SP}%{HIT_CNT_KW}%{SP}%{INT_TOKEN:hit_cnt}%{SP}(?:%{FIRST_HIT:hit_kind}|%{INT_TOKEN:interval_seconds}%{SECOND_INTERVAL})%{HIT_STAMPS}",
            body(first),
            body(port),
        ),
    ]


CISCO_LEXICON = [
    ("SP", [" "], ["_"], "Single separating space"),
    ("LT", ["<"], [">"], "Opening angle bracket of the syslog priority"),
    ("GT", [">"], ["<"], "Closing angle bracket of the syslog priority"),
    ("COLON", [":"], [";"], "Colon separator"),
    ("COMMA", [","], [";"], "Comma separator"),
    ("LBRACKET", ["["], ["]"], "Opening square bracket of hit stamps"),
    ("RBRACKET", ["]"], ["["], "Closing square bracket of hit stamps"),
    ("LPAREN", ["("], [")"], "Opening parenthesis of the ICMP clause"),
    ("RPAREN", [")"], ["("], "Closing parenthesis of the ICMP clause"),
    ("DQUOTE", ['"'], ["'"], "Double quote around the ACL name"),
    ("PERCENT", ["%"], ["\\"], "Percent marker that opens an ASA message"),
    ("DASH", ["-"], ["_"], "Dash between ASA fields"),
    ("SLASH", ["/"], ["\\"], "Slash between interface, address and port"),
    ("ARROW", ["->"], ["<-"], "Arrow between source and destination of a denied flow"),
    ("DENY", ["Deny"], ["Permit"], "Deny verb of the ASA drop message"),
    ("SRC", ["src"], ["dst"], "Source endpoint marker"),
    ("DST", ["dst"], ["src"], "Destination endpoint marker"),
    ("BY", ["by"], ["BY"], "By-marker before the access-group clause"),
    ("ACCESS_GROUP", ["access-group"], ["access-list"], "Access-group keyword of the drop message"),
    ("ACCESS_LIST", ["access-list"], ["access-group"], "Access-list keyword of the denied-flow message"),
    ("DENIED", ["denied"], ["Deny"], "Denied verb of the access-list message"),
    ("TYPE_KW", ["type"], ["code"], "Type keyword of the ICMP clause"),
    ("CODE_KW", ["code"], ["type"], "Code keyword of the ICMP clause"),
    ("PROTOCOL_KW", ["protocol"], ["Protocol"], "Protocol keyword of the numbered deny message"),
    ("HIT_CNT_KW", ["hit-cnt"], ["hit count"], "Hit counter keyword"),
    ("FIRST_HIT", ["first hit"], ["second interval"], "First-hit tail of the hit counter"),
    ("SECOND_INTERVAL", ["-second interval"], ["first hit"], "Interval tail of the hit counter"),
    ("MSG_ID_106023", ["106023"], ["106100"], "Static ASA/PIX drop message id"),
    ("MSG_ID_106100", ["106100"], ["106023"], "Static ASA denied-flow message id"),
]


def cisco_lexicon() -> list[Literal]:
    return [
        Literal(name=name, values=values, negative_examples=negative, description=description)
        for name, values, negative, description in CISCO_LEXICON
    ]


def parser_definition(
    parser_id: str,
    family: str,
    payload: str | None,
    raw: str,
    required: list[str],
    applicability: list[CaptureCondition] | None = None,
) -> ParserDefinition:
    layers = [make_layer(id="envelope", composite="SYSLOG_NOYEAR_TAG" if payload is None else "SYSLOG_RFC3164")]
    if payload is None:
        layers.append(make_layer(
            id="kv",
            kind="codec",
            codec="kv",
            source=SourceRef(layer="envelope", path="/kv_body"),
            params={
                "pair_separator": ",",
                "key_value_separator": ":",
                "quotechar": '"',
                "allow_positionals": True,
                "strip_values": True,
            },
        ))
    else:
        layers.append(make_layer(id="event", composite=payload, source=SourceRef(layer="envelope", path="/asa_msg")))
    integer_fields = {
        "pri", "asa_severity", "asa_msg_id", "src_port", "dst_port",
        "hit_cnt", "icmp_type", "icmp_code", "interval_seconds",
    }
    static_value = family.split(".", 1)[1] if family.startswith("cisco.") else None
    schema = [
        FieldSpec(
            name=name,
            source=f"$.{name}",
            required=True,
            category="static" if name == "asa_msg_id" else "dynamic",
            type="integer" if name in integer_fields else "ip" if name in {"src_ip", "dst_ip"} else "hex" if name.startswith("hit_") and name.endswith("_hex") else "string",
            description=f"Captured field {name}",
            value=static_value if name == "asa_msg_id" else None,
        )
        for name in required
    ]
    return ParserDefinition(
        parser_id=parser_id,
        family=family,
        layers=layers,
        applicability=applicability or [],
        required_fields=required,
        record_schema=schema,
        description=f"Parser for semantic variant {parser_id}",
        # Сид-кейс: expected перестирается прогоном корпуса ниже (build_cisco_snapshot).
        evidence=[EvidenceCase(raw=raw, expected={name: "" for name in required})],
        negative_evidence=["unrelated log line"],
    )


@lru_cache(maxsize=1)
def _assemble_cisco_snapshot() -> RegistrySnapshot:
    raws = CORPUS.read_text(encoding="utf-8").splitlines()
    first = raws[0]
    port = next(raw for raw in raws if "Deny tcp src" in raw)
    icmp = next(raw for raw in raws if "Deny icmp src" in raw)
    numbered = next(raw for raw in raws if "Deny protocol 47" in raw)
    kv = next(raw for raw in raws if "IPSSI:" in raw)
    def cisco_conditions(app: str, host: bool) -> list[CaptureCondition]:
        return [
            CaptureCondition(field="app", equals=app),
            CaptureCondition(field="host", present=host),
        ]

    parsers = [
        parser_definition(
            "cisco.106023.ports.asa_hostless", "cisco.106023", "ASA_106023_PORTS", port,
            ["pri", "app", "asa_msg_id", "protocol", "src_ip", "src_port", "dst_ip", "dst_port"],
            cisco_conditions("ASA", False),
        ),
        parser_definition(
            "cisco.106023.ports.asa_host", "cisco.106023", "ASA_106023_PORTS", port,
            ["pri", "app", "asa_msg_id", "protocol", "src_ip", "src_port", "dst_ip", "dst_port"],
            cisco_conditions("ASA", True),
        ),
        parser_definition(
            "cisco.106023.ports.pix_host", "cisco.106023", "ASA_106023_PORTS", port,
            ["pri", "app", "asa_msg_id", "protocol", "src_ip", "src_port", "dst_ip", "dst_port"],
            cisco_conditions("PIX", True),
        ),
        parser_definition(
            "cisco.106023.icmp.asa_hostless", "cisco.106023", "ASA_106023_ICMP", icmp,
            ["pri", "app", "asa_msg_id", "protocol", "src_ip", "dst_ip", "icmp_type", "icmp_code"],
            cisco_conditions("ASA", False),
        ),
        parser_definition(
            "cisco.106023.icmp.asa_host", "cisco.106023", "ASA_106023_ICMP", icmp,
            ["pri", "app", "asa_msg_id", "protocol", "src_ip", "dst_ip", "icmp_type", "icmp_code"],
            cisco_conditions("ASA", True),
        ),
        parser_definition(
            "cisco.106023.icmp.pix_host", "cisco.106023", "ASA_106023_ICMP", icmp,
            ["pri", "app", "asa_msg_id", "protocol", "src_ip", "dst_ip", "icmp_type", "icmp_code"],
            cisco_conditions("PIX", True),
        ),
        parser_definition(
            "cisco.106023.numbered.asa_hostless", "cisco.106023", "ASA_106023_NUMBERED", numbered,
            ["pri", "app", "asa_msg_id", "protocol", "src_ip", "dst_ip"],
            cisco_conditions("ASA", False),
        ),
        parser_definition(
            "cisco.106100.first_hit.asa_host", "cisco.106100", "ASA_106100_ACCESS_LIST", first,
            ["pri", "app", "asa_msg_id", "protocol", "src_ip", "src_port", "dst_ip", "dst_port", "hit_cnt"],
            [*cisco_conditions("ASA", True), CaptureCondition(field="hit_kind", equals="first hit")],
        ),
        parser_definition(
            "cisco.106100.interval.asa_host", "cisco.106100", "ASA_106100_ACCESS_LIST", first,
            ["pri", "app", "asa_msg_id", "protocol", "src_ip", "src_port", "dst_ip", "dst_port", "hit_cnt"],
            [*cisco_conditions("ASA", True), CaptureCondition(field="interval_seconds", present=True)],
        ),
        parser_definition(
            "cisco.106100.interval.asa_hostless", "cisco.106100", "ASA_106100_ACCESS_LIST", first,
            ["pri", "app", "asa_msg_id", "protocol", "src_ip", "src_port", "dst_ip", "dst_port", "hit_cnt"],
            [*cisco_conditions("ASA", False), CaptureCondition(field="interval_seconds", present=True)],
        ),
        parser_definition(
            "ipssi.kv", "ipssi", None, kv,
            ["pri", "app", "Protocol", "SrcIP", "DstIP"],
        ),
    ]
    snapshot = build_snapshot(
        literals=[
            Literal(
                name="ASA_APP",
                values=["ASA", "PIX"],
                description="ASA or PIX application marker",
                negative_examples=["Cisco"],
            ),
            *cisco_lexicon(),
        ],
        atoms=cisco_atoms(),
        composites=cisco_composites(raws),
        parsers=parsers,
        family_descriptions={
            "cisco.106023": "ASA/PIX access-list deny decisions with protocol-specific endpoints",
            "cisco.106100": "ASA access-list denied flows with first-hit or interval hit counters",
            "ipssi": "IPSSI connection events with key-value payloads",
        },
    )
    evidence = {parser.parser_id: [] for parser in snapshot.parsers}
    for raw in raws:
        matches = [
            (parser, execute_parser(snapshot, parser, raw))
            for parser in snapshot.parsers
        ]
        matches = [(parser, result) for parser, result in matches if result["ok"]]
        if len(matches) != 1:
            raise ValueError(f"invalid_cisco_coverage:{matches}:{raw}")
        parser, result = matches[0]
        expected = {name: result["captures"][name] for name in parser.required_fields}
        evidence[parser.parser_id].append(EvidenceCase(raw=raw, expected=expected))
    parsers = [
        parser.model_copy(update={"evidence": evidence[parser.parser_id]})
        for parser in snapshot.parsers
    ]
    return enrich_record_schemas(snapshot.model_copy(update={"parsers": parsers}))


CACHE_DIR = Path(__file__).resolve().parents[1] / ".cache"


def _cache_key() -> str:
    """Ключ = контент сборщика, корпуса и всего domain/engine + версии парсеров
    паттернов: правка движка или примера сбрасывает кэш, правки вне их — нет."""
    import hashlib
    from importlib.metadata import version

    from regex import __version__ as regex_version

    package_root = Path(__file__).resolve().parents[2] / "src" / "parser_agent"
    sources = [Path(__file__), CORPUS, *sorted((package_root / "domain").rglob("*.py")),
               *sorted((package_root / "engine").rglob("*.py"))]
    digest = hashlib.sha256()
    digest.update(f"{version('pydantic')}|{regex_version}\n".encode())
    for source in sources:
        digest.update(source.name.encode())
        digest.update(source.read_bytes())
    return digest.hexdigest()[:16]


@lru_cache(maxsize=1)
def _shared_cisco_snapshot() -> RegistrySnapshot:
    """Сборка один раз на процесс, переиспользование между прогонами через диск-кэш.

    Кэш пинится на domain/engine/сборщик/корпус (см. _cache_key): «валидно
    относительно текущего кода» сохраняется — любой дрейф движка меняет ключ.
    Читаем через model_validate_json: битый/неполный файл падает в доменную
    валидацию и трактуется как промах кэша, а не как повреждённые данные.
    """
    cache_path = CACHE_DIR / f"cisco_snapshot-{_cache_key()}.json"
    if cache_path.exists():
        try:
            return RegistrySnapshot.model_validate_json(cache_path.read_text(encoding="utf-8"))
        except Exception:
            pass  # гонка второго воркера или битый файл — пересобираем
    snapshot = _assemble_cisco_snapshot()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    staging = cache_path.with_name(f"{cache_path.name}.{os.getpid()}.tmp")
    staging.write_text(snapshot.model_dump_json(), encoding="utf-8")
    os.replace(staging, cache_path)  # атомарно: читатель не видит неполный файл
    return snapshot


def build_cisco_snapshot() -> RegistrySnapshot:
    """Сборка корпуса с coverage-прогоном — самая дорогая операция тестов (~минута),
    а зовут её десятки раз. Собираем один раз на процесс и кэшируем на диск;
    наружу — глубокая копия: RegistryModel не frozen, общий снапшот мутировать нельзя."""
    return _shared_cisco_snapshot().model_copy(deep=True)


def publish_cisco() -> dict:
    snapshot = build_cisco_snapshot()
    saved = registry_storage.save_draft(snapshot)
    result = registry_storage.publish_draft(saved["draft_id"])
    if not result["ok"]:
        raise RuntimeError(json.dumps(result, ensure_ascii=False))
    return result


def main() -> None:
    result = publish_cisco()
    print(json.dumps({"publication": result, "counts": registry_storage.counts()}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
