"""Output plan -> ``.ksy`` text."""

from __future__ import annotations

from ksygen.plan import Plan, PlanEnum, PlanItem, PlanType, TypeRef
from ksygen.yamlout import Expr, Mapping, Sequence, dump


def write(plan: Plan, header: list[str]) -> str:
    """The ``.ksy`` text for ``plan``, with ``header`` as the leading comment lines."""
    doc = Mapping()
    meta = Mapping()
    meta.add("id", plan.meta_id)
    meta.add("title", plan.title)
    if plan.ks_version is not None:
        meta.add("ks-version", plan.ks_version)
    meta.add("endian", plan.endian)
    if plan.encoding is not None:
        meta.add("encoding", plan.encoding)
    doc.add("meta", meta)
    if plan.root.seq:
        doc.add("seq", _items(plan.root.seq))
    if plan.root.instances:
        doc.add("instances", _instances(plan.root.instances))
    if plan.types:
        types = Mapping()
        for plan_type in plan.types:
            types.add(plan_type.id, _type(plan_type))
        doc.add("types", types)
    if plan.enums:
        enums = Mapping()
        for plan_enum in plan.enums:
            enums.add(plan_enum.id, _enum(plan_enum))
        doc.add("enums", enums)
    return dump(doc, header)


def _type(plan_type: PlanType) -> Mapping:
    node = Mapping()
    if plan_type.doc is not None:
        node.add("doc", plan_type.doc)
    if plan_type.seq:
        node.add("seq", _items(plan_type.seq))
    if plan_type.instances:
        node.add("instances", _instances(plan_type.instances))
    return node


def _items(items: list[PlanItem]) -> Sequence:
    seq = Sequence()
    for item in items:
        seq.add(_item_body(item, with_id=True), comments=_todo_lines(item))
    return seq


def _instances(items: list[PlanItem]) -> Mapping:
    node = Mapping()
    for item in items:
        node.add(item.id, _item_body(item, with_id=False), comments=_todo_lines(item))
    return node


def _todo_lines(item: PlanItem) -> list[str]:
    return [f"TODO({todo.code}): {todo.message}" for todo in item.todos]


def _item_body(item: PlanItem, *, with_id: bool) -> Mapping:
    body = Mapping()
    if with_id:
        body.add("id", item.id)
    if item.type is not None:
        if isinstance(item.type, TypeRef):  # pragma: no cover - resolved by the planner
            raise ValueError(f"unresolved type reference {item.type.record_id}")
        body.add("type", item.type)
    if item.size is not None:
        body.add("size", item.size)
    if item.encoding is not None:
        body.add("encoding", item.encoding)
    if item.enum is not None:
        body.add("enum", item.enum)
    if item.repeat is not None:
        body.add("repeat", item.repeat)
    if item.repeat_expr is not None:
        body.add("repeat-expr", item.repeat_expr)
    if item.pos is not None:
        body.add("pos", item.pos)
    if item.value is not None:
        body.add("value", Expr(item.value))
    if item.doc is not None:
        body.add("doc", item.doc)
    if item.orig_id is not None:
        body.add("-orig-id", item.orig_id)
    if item.role is not None:
        body.add("-ksygen-role", item.role)
    return body


def _enum(plan_enum: PlanEnum) -> Mapping:
    node = Mapping()
    for value in plan_enum.values:
        node.add(
            value.value,
            value.id,
            comments=[f"TODO({t.code}): {t.message}" for t in value.todos],
        )
    return node
