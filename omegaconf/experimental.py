"""Experimental operations, without a compatibility guarantee."""

import re
from collections.abc import Callable
from enum import Enum
from typing import Any, Iterator

from . import Container, OmegaConf, TupleConfig, read_write
from ._control import _Control
from ._impl import _is_recursive_container
from ._key_path import _escape_key, _unescape_key
from ._missing import _EscapedMissing, _has_missing_spelling
from ._utils import (
    _get_value,
    _is_missing_literal,
    _is_special,
    _schema_validation,
    is_primitive_dict,
    is_structured_config,
)
from ._validation_context import _literal_input_context
from .base import Node, UnionNode, _copy_with_parent
from .basecontainer import BaseContainer
from .errors import ValidationError
from .nodes import ValueNode

__all__ = [
    "control",
    "escape_key",
    "unescape_key",
    "escape_value",
    "unescape_value",
    "from_input",
]

control: _Control = _Control()
"""Experimental process-wide runtime controls. See the syntax-cache guide."""

_INTERPOLATION_OPEN = re.compile(r"(?<!\\)(\\*)\$\{")


def escape_key(key: str) -> str:
    r"""Escape one literal key segment for a config path (experimental).

    For example, ``a.b`` becomes ``a\.b``. This is for path syntax, not for
    renaming stored mapping keys. Select an empty key with ``[]``.
    """
    return _escape_key(key)


def unescape_key(key: str) -> str:
    """Decode recognized escapes in one key segment (experimental).

    This does not split a path. Unknown escapes retain their backslash.
    """
    return _unescape_key(key)


def _escape_string(value: str) -> str:
    if _has_missing_spelling(value):
        return "\\" + value
    return _INTERPOLATION_OPEN.sub(lambda match: match[1] * 2 + r"\${", value)


def _unescape_string(value: str) -> str:
    if isinstance(value, _EscapedMissing):
        return str(value)
    if value.startswith("\\") and _has_missing_spelling(value):
        return value[1:]
    return _INTERPOLATION_OPEN.sub(
        lambda match: (
            "\\" * ((len(match[1]) - 1) // 2) + "${" if len(match[1]) % 2 else match[0]
        ),
        value,
    )


def _transform_value(value: Any, transform: Callable[[str], str]) -> Any:
    ancestors: set[int] = set()
    memo: dict[int, Any] = {}

    def visit(item: Any) -> Any:
        if is_structured_config(item):
            raise ValidationError("Cannot transform raw structured config objects")
        if isinstance(item, Node):
            ancestor = item
            while (parent := ancestor._get_parent()) is not None:
                ancestor = parent
            for source in (item, ancestor):
                for node in _nodes(source):
                    content = node._value()
                    if is_structured_config(content):
                        raise ValidationError(
                            "Cannot transform raw structured config objects"
                        )
                    if isinstance(node, ValueNode) and isinstance(
                        content, (dict, list, tuple)
                    ):
                        raise ValidationError(
                            "Cannot transform containers stored in scalar config nodes"
                        )
            # Copy ancestor context too, so a returned subtree has no live
            # parent or relative-interpolation dependency on the source graph.
            result = _copy_with_parent(item, preserve_readonly=True)
            for node in _nodes(result):
                content = node._value()
                if (
                    isinstance(content, str)
                    and not isinstance(content, Enum)
                    and not node._is_missing()
                ):
                    # Missing escapes are decoded on storage. Restore the
                    # storage spelling before applying a syntax transform.
                    if isinstance(content, _EscapedMissing):
                        content = "\\" + str(content)
                    transformed = transform(content)
                    if _is_missing_literal(transformed) and isinstance(
                        node._get_parent_container(), TupleConfig
                    ):
                        raise ValidationError("TupleConfig elements cannot be missing")
                    with read_write(node):
                        node._set_value(transformed)
            return result
        if isinstance(item, (dict, list, tuple)):
            identity = id(item)
            if identity in ancestors:
                raise ValidationError("Cannot transform a recursive input container")
            if identity in memo:
                return memo[identity]
            ancestors.add(identity)
            try:
                if isinstance(item, dict):
                    result = {key: visit(child) for key, child in item.items()}
                else:
                    children = [visit(child) for child in item]
                    result = tuple(children) if isinstance(item, tuple) else children
                memo[identity] = result
                return result
            finally:
                ancestors.remove(identity)
        if isinstance(item, str) and not isinstance(item, Enum):
            return transform(item)
        return item

    return visit(value)


def escape_value(value: Any) -> Any:
    r"""Escape string values for one OmegaConf interpretation (experimental).

    Recursively copies dicts, lists, tuples and config nodes, escaping ``${``
    and literal missing-value spellings while preserving backslashes.
    Stored mapping keys and ordinary non-string values remain unchanged. Raw
    dataclass and attrs classes or instances are rejected, including when
    nested in containers. Config copies preserve node types, flags and copied
    ancestor context without resolving expressions. Existing missing nodes
    remain missing; escape caller text before constructing its first config to
    preserve a literal ``???``.

    Native containers stored inside scalar config nodes are unsupported,
    including in copied ancestor context. Use ordinary config containers.

    Config transforms retain typed validation and can raise normal validation
    errors when the transformed value is incompatible with its node.

    Escaping adds one layer; it is not idempotent. Subsequent resolution or
    reconstruction of decoded strings can interpret them again.
    """
    return _transform_value(value, _escape_string)


def unescape_value(value: Any) -> Any:
    """Remove one value-escape layer without resolving it (experimental).

    Recursively copies native containers and config nodes, preserving stored
    mapping keys. A config result retains its node types and flags. Unescaped
    expressions become active on subsequent reads; malformed decoded text or
    incompatible typed values can raise normal config validation errors. Raw
    dataclass and attrs classes or instances are rejected, including when
    nested in containers. Config transforms retain typed validation and can
    raise normal validation errors when the transformed value is incompatible
    with its node.

    Native containers stored inside scalar config nodes are unsupported,
    including in copied ancestor context. Use ordinary config containers.
    """
    return _transform_value(value, _unescape_string)


def from_input(schema: Any, arguments: Any) -> Any:
    """Escape caller arguments, validate against schema, and export objects.

    This experimental helper composes ``escape_value(arguments)``,
    ``OmegaConf.merge(OmegaConf.structured(schema), ...)`` and
    ``OmegaConf.to_object()``. Both inputs remain unchanged. Defaults, normal
    conversion, required fields and unknown-field checks still apply.

    Raw dataclass and attrs classes or instances are unsupported in caller
    arguments, including when nested. Pass structured caller values as ordinary
    containers. The schema may still be a structured class or instance.

    Caller strings, including strings produced by schema conversion, stay
    literal. Active interpolations in schema defaults raise
    InterpolationResolutionError when evaluated. Resolvers are disabled during
    construction, merge and object export, including built-in and cached
    resolvers. Escaped defaults can still contain literal interpolation text.
    """
    with _literal_input_context(True):
        return OmegaConf.to_object(
            OmegaConf.merge(OmegaConf.structured(schema), escape_value(arguments))
        )


def _nodes(node: Node) -> Iterator[Node]:
    yield node
    content = node.__dict__.get("_content")
    if isinstance(content, Node):
        yield from _nodes(content)
    elif isinstance(content, (dict, list)):
        for child in content.values() if isinstance(content, dict) else content:
            yield from _nodes(child)


def _copy_input(value: Any) -> Any:
    if isinstance(value, Node):
        result = _copy_with_parent(value)
        _normalize_source_flags(result)
        return result
    if is_primitive_dict(value):
        return {key: _copy_input(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        children = [_copy_input(child) for child in value]
        return tuple(children) if isinstance(value, tuple) else children
    return value


def _supplied_children(node: Node) -> Iterator[tuple[Any, Node]]:
    if isinstance(node, UnionNode):
        content = node._value()
        if isinstance(content, Node):
            yield from _supplied_children(content)
        return
    content = node.__dict__.get("_content")
    if isinstance(content, dict):
        yield from content.items()
    elif isinstance(content, list):
        yield from enumerate(content)


def _normalize_source_flags(node: Node) -> None:
    for child in _nodes(node):
        child._metadata.flags = {}
        child._invalidate_flags_cache()


def _clear_overwritten_interpolations(target: Node, supplied: Node) -> None:
    if supplied._is_missing():
        return
    if target._is_interpolation():
        from . import MISSING

        target._set_value(MISSING)
    if isinstance(target, Container) and isinstance(
        target.__dict__["_content"], (dict, list)
    ):
        for key, child in _supplied_children(supplied):
            existing = target._get_child(key, validate_access=False)
            if isinstance(existing, Node):
                _clear_overwritten_interpolations(existing, child)


def _apply_destination_object_policy(target: Node, supplied: Node) -> None:
    """Carry each destination node's object policy onto the private source copy."""
    if not isinstance(target, Container):
        return
    if not isinstance(target.__dict__.get("_content"), (dict, list)):
        policy = target._get_flag("allow_objects")
        for _, child in _supplied_children(supplied):
            child._set_flag("allow_objects", policy)
        return
    for key, child in _supplied_children(supplied):
        existing = target._get_child(key, validate_access=False)
        if isinstance(existing, Node):
            child._set_flag("allow_objects", existing._get_flag("allow_objects"))
            _apply_destination_object_policy(existing, child)
        else:
            child._set_flag("allow_objects", target._get_flag("allow_objects"))


def _validate_supplied(target: Node, supplied: Node) -> None:
    if isinstance(target, ValueNode) and not _is_special(target):
        target.validate_and_convert(target._value())
        return
    if not isinstance(target, Container):
        return
    for key, child in _supplied_children(supplied):
        if child._is_missing() or child._is_interpolation():
            continue
        existing = target._get_child(key)
        assert isinstance(existing, Node)
        _validate_supplied(existing, child)


def _validate(cfg: Container, overrides: Any, *, in_place: bool = False) -> None:
    """Validate supplied fields against cfg without conversion or resolution.

    Only supplied fields are checked; omitted required fields are allowed.
    Validation does not read structured defaults or invoke their factories.
    Interpolations are deferred, so their eventual types are not guaranteed.

    By default both inputs remain unchanged. With in_place=True, the caller
    must own cfg's graph, including its ancestor context. Validation merges
    into cfg and can change its contents, metadata, flags and caches, including
    after failure. Readonly flags within cfg are cleared. Supplied nodes are
    still copied before merge; aliases into cfg's owned graph observe changes.

    This private experiment returns None or raises a validation error.
    It does not attach a schema to the original overrides.
    """
    if not isinstance(cfg, BaseContainer):
        raise TypeError("cfg must be an OmegaConf container")
    if _is_recursive_container(overrides):
        raise ValidationError("Cannot validate a recursive input container")
    target = cfg if in_place else _copy_with_parent(cfg)
    assert isinstance(target, BaseContainer)
    token = _schema_validation.set(True)
    try:
        supplied = _copy_input(overrides)
        if in_place:
            for node in _nodes(target):
                node._set_flag("readonly", False)
        if _is_special(supplied):
            target._set_value(_get_value(supplied))
            return
        if not isinstance(supplied, BaseContainer):
            supplied = OmegaConf.create(
                supplied,
                # Object support is checked by the eventual destination node.
                # Keep raw patches permissive until that destination is known.
                flags={"allow_objects": True},
            )
            supplied = _copy_input(supplied)
        _apply_destination_object_policy(target, supplied)
        _clear_overwritten_interpolations(target, supplied)
        try:
            target._merge_with(supplied, _allow_readonly_target=True)
        except TypeError as exc:
            target._format_and_raise(
                key=None, value=overrides, cause=ValidationError(str(exc))
            )
        _validate_supplied(target, supplied)
    finally:
        _schema_validation.reset(token)
