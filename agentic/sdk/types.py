"""Public request and result bases; each domain defines concrete dataclasses."""
from agentic.protocol.codec import to_data

class Request:
    def to_params(self):return to_data(self)

class Result:
    def to_dict(self):return to_data(self)
