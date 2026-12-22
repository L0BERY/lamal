"""JSON-compatible runtime values shared by examples and the reference evaluator."""


class Keyed(list):
    """Keep insertion order for output, compare keys with language equality."""

    def __init__(self, tag, items=()):
        super().__init__(items)
        self.mapping = tag == "dict"

    def key(self, item):
        return item[0] if self.mapping else item

    def position(self, key, check=None):
        for i, item in enumerate(self):
            if equal(self.key(item), key, check):
                return i
        return len(self)

    def add(self, item, check=None):
        i = self.position(self.key(item), check)
        if i == len(self):
            self.append(item)
        elif self.mapping:
            self[i] = item


def equal(left, right, check=None):
    """Compare same-type values, including deeply nested records and variants."""
    pending = [(left, right)]
    while pending:
        if check:
            check()
        a, b = pending.pop()
        if a is b:
            continue
        if isinstance(a, dict):
            if a.keys() != b.keys():
                return False
            pending.extend((a[k], b[k]) for k in a)
        elif isinstance(a, Keyed):
            if len(a) != len(b):
                return False
            for entry in a:
                i = b.position(a.key(entry), check)
                if i == len(b):
                    return False
                if a.mapping:
                    pending.append((entry[1], b[i][1]))
        elif isinstance(a, list):
            if len(a) != len(b):
                return False
            pending.extend(zip(a, b))
        elif a != b:
            return False
    return True
