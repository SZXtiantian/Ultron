"""Public SDK failures, shared with Kernel and adapters."""
class AgenticError(Exception):
    def __init__(self, code: str, message: str, details: dict | None = None):
        self.code, self.message, self.details = code, message, details
        super().__init__(f"{code}: {message}")

    def to_dict(self):
        return {'code':self.code,'message':self.message,**({'details':self.details} if self.details is not None else {})}

