import json
from functools import lru_cache
from pathlib import Path

from normalization_agent.domain.models.registry import (
    FieldDefinition,
    MappingRule,
    NormalizationEvidence,
    LookupDefinition,
    NormalizationDefinition,
    NormalizationSnapshot,
    SemanticValue,
    ValueSet,
)
from parser_agent.domain.models.contracts import parser_output_contract
from parser_agent.engine import execute_parser
from parser_agent.domain import Atom, Composite, FieldSpec, Literal, RegistrySnapshot


ACCEPTED = "solaris.sshd.accepted_publickey"
FAILED = "solaris.sshd.failed_password"
SECOND_ACCEPTED_RAW = "<134>Mar 10 15:20:05 host4 sshd[571]: [ID 800047 auth.info] Accepted publickey for jes from 192.168.1.4 port 8080 ssh2"

SSH_PROTOCOL_COMPOSITES = {
    "solaris.sshd.accepted_keyboard_interactive": "SSHD_ACCEPTED_KEYBOARD_INTERACTIVE",
    "solaris.sshd.accepted_password": "SSHD_ACCEPTED_PASSWORD",
    "solaris.sshd.accepted_publickey": "SSHD_ACCEPTED_PUBLICKEY",
    "solaris.sshd.failed_keyboard_interactive": "SSHD_FAILED_KEYBOARD_INTERACTIVE",
    "solaris.sshd.failed_password": "SSHD_FAILED_PASSWORD",
}


@lru_cache(maxsize=1)
def solaris_release() -> RegistrySnapshot:
    path = Path(__file__).resolve().parents[1] / "fixtures/normalization/solaris_release.json"
    base = RegistrySnapshot.model_validate(json.loads(path.read_text(encoding="utf-8")))
    prefix = Literal(
        name="SSH_PREFIX",
        values=["ssh"],
        negative_examples=["tcp"],
        description="Literal ssh prefix in the protocol token.",
    ).identified()
    revision = Atom(
        name="SSH_PROTOCOL_REVISION",
        pattern="[12]",
        positive_examples=["2"],
        negative_examples=["3"],
        description="Syntactic revision digit following the ssh prefix.",
    ).identified()
    protocol = Composite(
        name="SSH_PROTOCOL",
        pattern="%{SSH_PREFIX}%{SSH_PROTOCOL_REVISION:protocol_revision}",
        dependencies={"SSH_PREFIX": prefix.id, "SSH_PROTOCOL_REVISION": revision.id},
        positive_examples=["ssh2"],
        negative_examples=["ssh3", "ssh"],
        description="SSH token preserving the raw token and extracting its revision digit.",
    ).identified()
    composites = []
    for component in base.composites:
        if component.name in SSH_PROTOCOL_COMPOSITES.values():
            pattern = component.pattern.removesuffix("%{WORD}") + "%{SSH_PROTOCOL:protocol_token}"
            dependencies = {**component.dependencies, "SSH_PROTOCOL": protocol.id}
            dependencies.pop("WORD", None)
            component = component.model_copy(update={"pattern": pattern, "dependencies": dependencies}).identified()
        composites.append(component)
    changed_ids = {
        old.name: (old.id, new.id)
        for old, new in zip(base.composites, composites)
        if old.id != new.id
    }
    composites = [
        component.model_copy(update={
            "dependencies": {
                name: changed_ids.get(name, (pin, pin))[1]
                for name, pin in component.dependencies.items()
            },
        }).identified()
        if any(pin != changed_ids.get(name, (pin, pin))[1] for name, pin in component.dependencies.items())
        else component
        for component in composites
    ]
    parsers = []
    for parser in base.parsers:
        if parser.parser_id in SSH_PROTOCOL_COMPOSITES:
            parser = parser.model_copy(update={
                "required_fields": [*parser.required_fields, "protocol_token", "protocol_revision"],
                "record_schema": [
                    *parser.record_schema,
                    FieldSpec(
                        name="protocol_token",
                        source="$.protocol_token",
                        type="string",
                        description="Raw syntactic SSH protocol token preserved by the parser.",
                    ),
                    FieldSpec(
                        name="protocol_revision",
                        source="$.protocol_revision",
                        type="integer",
                        description="Syntactic revision digit extracted from the SSH token.",
                    ),
                ],
                "evidence": [
                    case.model_copy(update={"expected": {
                        **case.expected,
                        "protocol_token": "ssh2",
                        "protocol_revision": "2",
                    }})
                    for case in parser.evidence
                ],
            })
        parsers.append(parser)
    return base.model_copy(update={
        "version": base.version + 1,
        "literals": sorted([*base.literals, prefix], key=lambda item: item.name),
        "atoms": sorted([*base.atoms, revision], key=lambda item: item.name),
        "composites": sorted([*composites, protocol], key=lambda item: item.name),
        "parsers": parsers,
    })


def normalization_fields() -> list[FieldDefinition]:
    return [
        FieldDefinition(name="username", type="string", description="Имя учётной записи в событии аутентификации SSH.", examples=["ekoz", "user1"], aliases=["user", "account"]),
        FieldDefinition(name="source_ip", type="ip", description="IP-адрес удалённой стороны SSH-подключения.", examples=["192.168.1.2"], aliases=["src_ip"]),
        FieldDefinition(name="source_port", type="integer", description="TCP-порт удалённой стороны SSH-подключения.", examples=[8080], aliases=["src_port"]),
        FieldDefinition(name="service_name", type="string", description="Имя службы, создавшей событие аутентификации.", examples=["sshd"], aliases=["program"]),
        FieldDefinition(name="outcome", type="string", description="Семантический результат попытки аутентификации.", examples=["success", "failure"], value_set="auth_outcome"),
        FieldDefinition(name="auth_method", type="string", description="Метод аутентификации, доказанный контекстом конкретного parser.", examples=["publickey", "password"], value_set="auth_method"),
        FieldDefinition(name="protocol", type="string", description="Семантический протокол, полученный lookup из сохранённого parser token.", examples=["ssh"]),
        FieldDefinition(name="protocol_version", type="integer", description="Ревизия протокола, синтаксически извлечённая Parser.", examples=[2]),
    ]


def value_sets() -> list[ValueSet]:
    return [
        ValueSet(name="auth_outcome", description="Допустимые результаты аутентификации.", values=[
            SemanticValue(value="success", description="Сервер принял попытку аутентификации."),
            SemanticValue(value="failure", description="Сервер отклонил попытку аутентификации."),
            SemanticValue(value="unknown", description="Событие не доказывает результат аутентификации."),
        ]),
        ValueSet(name="auth_method", description="Допустимые методы SSH-аутентификации.", values=[
            SemanticValue(value="publickey", description="Аутентификация по открытому ключу."),
            SemanticValue(value="password", description="Аутентификация по паролю."),
        ]),
    ]


def lookups() -> list[LookupDefinition]:
    return [LookupDefinition(
        name="ssh_protocol",
        description="Семантическое соответствие сохранённого SSH token имени протокола.",
        entries={"ssh2": "ssh"},
        on_unknown="error",
    )]


def _rules(parser_id: str, outcome: str, method: str) -> list[MappingRule]:
    prefix = "accepted" if outcome == "success" else "failed"
    return [
        MappingRule(name=f"{prefix}_username", field="username", kind="capture", source="$.username"),
        MappingRule(name=f"{prefix}_source_ip", field="source_ip", kind="capture", source="$.src_ip"),
        MappingRule(name=f"{prefix}_source_port", field="source_port", kind="capture", source="$.src_port"),
        MappingRule(name=f"{prefix}_service_name", field="service_name", kind="capture", source="$.program"),
        MappingRule(name=f"{prefix}_outcome", field="outcome", kind="constant", source=outcome),
        MappingRule(name=f"{prefix}_auth_method", field="auth_method", kind="constant", source=method),
        MappingRule(name=f"{prefix}_protocol", field="protocol", kind="lookup", source="$.protocol_token", lookup="ssh_protocol"),
        MappingRule(name=f"{prefix}_protocol_version", field="protocol_version", kind="capture", source="$.protocol_revision"),
    ]


def _evidence(snapshot: RegistrySnapshot, parser_id: str, outcome: str, method: str, raws: list[str]) -> list[NormalizationEvidence]:
    parser = next(item for item in snapshot.parsers if item.parser_id == parser_id)
    result = []
    for raw in raws:
        parsed = execute_parser(snapshot, parser, raw)
        if not parsed["ok"]:
            raise ValueError(f"invalid Solaris normalization fixture: {parsed['error']}")
        captures = parsed["captures"]
        result.append(NormalizationEvidence(raw=raw, expected={
            "username": captures["username"],
            "source_ip": captures["src_ip"],
            "source_port": int(captures["src_port"]),
            "service_name": "sshd",
            "outcome": outcome,
            "auth_method": method,
            "protocol": "ssh",
            "protocol_version": 2,
        }))
    return result


def profiles(snapshot: RegistrySnapshot) -> list[NormalizationDefinition]:
    accepted_parser = next(item for item in snapshot.parsers if item.parser_id == ACCEPTED)
    failed_parser = next(item for item in snapshot.parsers if item.parser_id == FAILED)
    accepted_raws = [accepted_parser.evidence[0].raw, SECOND_ACCEPTED_RAW]
    failed_raws = [item.raw for item in failed_parser.evidence]
    required = [field.name for field in normalization_fields()]
    return [
        NormalizationDefinition(
            parser_id=ACCEPTED,
            parser_release=snapshot.version,
            parser_schema_version=parser_output_contract(accepted_parser, snapshot.version).schema_version,
            rules=_rules(ACCEPTED, "success", "publickey"),
            required_fields=required,
            allowed_fields=required,
            evidence=_evidence(snapshot, ACCEPTED, "success", "publickey", accepted_raws),
            negative_evidence=failed_raws,
        ),
        NormalizationDefinition(
            parser_id=FAILED,
            parser_release=snapshot.version,
            parser_schema_version=parser_output_contract(failed_parser, snapshot.version).schema_version,
            rules=_rules(FAILED, "failure", "password"),
            required_fields=required,
            allowed_fields=required,
            evidence=_evidence(snapshot, FAILED, "failure", "password", failed_raws),
            negative_evidence=accepted_raws,
        ),
    ]


def build_solaris_normalization_snapshot() -> NormalizationSnapshot:
    base = solaris_release()
    return NormalizationSnapshot(
        normalization_fields=sorted(normalization_fields(), key=lambda item: item.name),
        value_sets=sorted(value_sets(), key=lambda item: item.name),
        lookups=lookups(),
        normalization_profiles=profiles(base),
    ).identified()
