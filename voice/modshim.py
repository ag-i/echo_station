"""The old module names (server.py, phone.py, callagent.py) now stand for packages.

Each of them imports the names it used to define from the new files, so `import phone; phone.Agc(...)` still works.  What
a plain re-export cannot do is assignment: a test that sets `phone.AI_MIN_GAP_S = 0` or `server.announce = fake` would
only change the old module's copy, while the code reads its own module's.  `link` makes such an assignment reach every
part that has that name:

    modshim.link(__name__, "communication.phone.config", "communication.phone.dial", ...)
"""
import importlib
import sys
import types

_PARTS: dict[str, list[types.ModuleType]] = {}


class _Linked(types.ModuleType):
    def __setattr__(self, name, value):
        for part in _PARTS.get(self.__name__, ()):
            if name in vars(part):
                setattr(part, name, value)
        super().__setattr__(name, value)


def link(name: str, *parts: str) -> None:
    """Makes assignments to the module `name` also set the same name in each of the modules `parts`, where it exists."""
    _PARTS[name] = [importlib.import_module(p) for p in parts]
    sys.modules[name].__class__ = _Linked
