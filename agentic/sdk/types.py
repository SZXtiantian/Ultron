"""Public request and result bases; each domain defines concrete dataclasses."""
from dataclasses import fields
from agentic.protocol.codec import to_data

class Request:
    def to_params(self):return to_data(self)

class Result:
    def to_dict(self):return to_data(self)

    def __getitem__(self, key):
        """Read a declared result field by its wire name."""
        if isinstance(key, str) and any(field.name == key for field in fields(self)):
            return getattr(self, key)
        raise KeyError(key)
