"""While InternalModelSwitching is set (system/manager/parked_model.py) nothing steers and nothing engages."""
import ast
import itertools
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_always_lateral_is_off_while_the_driving_model_is_changed():
  tree = ast.parse((ROOT / "selfdrive/controls/controlsd.py").read_text())
  value = next(n.value for n in ast.walk(tree) if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "lateral_enabled")
  code = compile(ast.Expression(value), "<lateral_enabled>", "eval")
  for driving_gear, always, switching in itertools.product((False, True), repeat=3):
    params = type("P", (), {"get_bool": lambda self, key, v={"AlwaysLateral": always, "InternalModelSwitching": switching}: v[key]})()
    result = eval(code, {"driving_gear": driving_gear, "self": type("C", (), {"params": params})()})
    assert bool(result) == (driving_gear and always and not switching)


def test_selfdrived_refuses_to_engage_and_keeps_the_car_messages_going():
  source = (ROOT / "selfdrive/selfdrived/selfdrived.py").read_text()
  update = next(n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef) and n.name == "update_events")
  body = ast.unparse(update)
  # read before the first early return, so no state of the drive hides it
  assert body.index("self.params.get_bool('InternalModelSwitching')") < body.index("return")
  assert body.index("self.events.add(EventName.internalModelSwitching)") < body.index("return")
  starting = next(n.value for n in ast.walk(update) if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "model_starting")
  assert "not self.internal_model_switching" in ast.unparse(starting)   # selfdriveInitializing stops card
  event = (ROOT / "selfdrive/selfdrived/events.py").read_text().split("EventName.internalModelSwitching: {", 1)[1].split("\n  },", 1)[0]
  assert "ET.NO_ENTRY: NoEntryAlert(" in event and "AudibleAlert.none" in event
