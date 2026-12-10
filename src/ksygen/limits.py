"""Limits for untrusted input. Past a limit, ksygen stops with a ``limit`` error."""

from __future__ import annotations

from dataclasses import asdict, dataclass

MIB = 1024 * 1024


@dataclass(frozen=True, slots=True)
class Limits:
    timeout_seconds: float = 60.0
    data_file_bytes: int = 1 * MIB
    ksy_bytes: int = 1 * MIB
    compile_commands_bytes: int = 64 * MIB
    records: int = 10_000
    fields_per_record: int = 10_000
    nesting_depth: int = 64
    array_elements: int = 2**31 - 1
    enumerators: int = 65_536
    stubbed_includes: int = 256
    worker_output_bytes: int = 256 * MIB
    yaml_depth: int = 64
    sample_bytes: int = 64 * MIB
    sample_members: int = 1_000_000

    def to_json_obj(self) -> dict[str, float | int]:
        return dict(asdict(self))

    @classmethod
    def from_json_obj(cls, obj: object) -> Limits:
        if not isinstance(obj, dict):
            raise ValueError("limits are not an object")
        defaults = cls()
        values: dict[str, float | int] = {}
        for key, default in asdict(defaults).items():
            value = obj.get(key, default)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"limit {key} is not a number")
            values[key] = type(default)(value)
        return cls(**values)  # type: ignore[arg-type]


DEFAULT_LIMITS = Limits()
