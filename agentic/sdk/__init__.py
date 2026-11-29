"""Public SDK for clients, generated policies and Apps."""
__all__=['SDK']
def __getattr__(name):
    if name=='SDK':
        from .client import SDK
        return SDK
    raise AttributeError(name)
