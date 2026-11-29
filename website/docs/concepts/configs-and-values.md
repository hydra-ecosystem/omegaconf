---
title: Config containers
description: Read and change mapping and sequence configs.
---

`OmegaConf.create()` with no argument makes an empty `DictConfig`. A
dictionary also becomes a `DictConfig`, while a list becomes a `ListConfig`.
These containers can be nested. Values are stored as nodes; attribute or
item access returns their values. For example:

```python
>>> from omegaconf import OmegaConf
>>> cfg = OmegaConf.create({
...     "server": {
...         "host": "localhost",
...         "port": 80,
...     },
...     "users": ["a", "b"],
... })
>>> cfg.server.port
80
>>> cfg["server"]["port"]
80
>>> cfg.users[0]
'a'

```

Use attribute access for keys that work as Python attributes. Item access also
works for other keys and for list positions. You can change a value or add a
key to a `DictConfig` created from a plain dictionary:

```python
>>> cfg.server.port = 8080
>>> cfg.server["public-host"] = "example.org"
>>> cfg.server["public-host"]
'example.org'

```

Use `.get("key", default)` when a mapping key may not exist. To pass a config
to code expecting plain Python containers, use
[`OmegaConf.to_container()`](../reference/operations#convert-or-resolve).

Starting with 2.4.1, `setdefault()` returns the value stored in the config,
including any wrapping or type conversion. Mutating a returned container
therefore changes the config, while the supplied default remains separate:

```python
>>> default = []
>>> cfg = OmegaConf.create({})
>>> cfg.setdefault("entries", default).append(1)
>>> cfg.entries
[1]
>>> default
[]

```

`clear()` removes mapping entries without reading their values or evaluating
interpolations. It still enforces read-only, struct, and schema deletion
restrictions:

```python
>>> cfg = OmegaConf.create({"required": "???", "reference": "${absent}"})
>>> cfg.clear()
>>> len(cfg)
0

```

Dictionary keys may be `str`, `int`, `bool`, `float`, `bytes`, or Enum members.
An integer path element can refer to either the integer key `1` or the string
key `"1"`; a `DictConfig` cannot contain both because the path would be
ambiguous. This fallback does not infer other non-string key types from path
text.

## Sequence containers

Lists become mutable `ListConfig` values. In 2.4, tuples become structurally
immutable `TupleConfig` values. Use a list when you need to change individual elements;
replace the whole tuple when you need different tuple contents. The
[upgrade guide](../migration/2.4#tuple-inputs-no-longer-become-mutable-lists) explains the change from
earlier releases.

Starting with 2.4.1, sequence access accepts integer-like objects implementing
Python's `__index__` protocol. List assignment and `pop()` accept them too.
Extending a list with itself, including `cfg += cfg`, appends its original
elements once:

```python
>>> values = OmegaConf.create([1, 2])
>>> values.extend(values)
>>> list(values)
[1, 2, 1, 2]

```

`ListConfig.sort()` compares the public resolved values. Its key function
receives those same values and can read the config while it runs. Sorting keeps
the stored interpolation expressions and updates child paths to their new
positions:

```python
>>> entries = OmegaConf.create([{"rank": 2}, {"rank": 1}])
>>> entries.sort(key=lambda entry: entry.rank)
>>> entries[0].rank
1

```

Next, learn how to [mark a value as missing](./missing-values) when it must be
provided later.
