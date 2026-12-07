import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
p = ROOT / "backend/app/config.py"
s = p.read_text(encoding="utf-8")
s = s.replace(
    "    radar_injection_gate: float = 0.55",
    "    # Derived from the calibrated score distribution: D-grade chatter <= 0.37,\n"
    "    # C-grade single-fact posts ~0.50, A-grade cited analysis ~0.90.\n"
    "    # 0.62 keeps the D/C tail out of the radar feed.\n"
    "    radar_injection_gate: float = 0.62")
s = s.replace("    valid_answer_quality_gate: float = 0.50",
              "    valid_answer_quality_gate: float = 0.55")
p.write_text(s, encoding="utf-8")
print("gate updated")
