"""Create editable forms without overwriting annotations."""
import csv
from pathlib import Path

ROOT = Path.home()/".local/share/rgb-light/pilot"
NAMES = ("Monolith", "Supermoon", "Paegan Love Song", "Eat You Alive", "Street Spirit (Fade Out)",
         "Fillip", "Cosmos", "Clone")


def forms(root=ROOT):
    root.mkdir(exist_ok=True, parents=True)
    if not (root/"scores.csv").exists():
        with (root/"scores.csv").open("x", newline="") as out:
            w = csv.writer(out, delimiter=";")
            w.writerow(["Трек","Вариант","Удары","Структура","Разнообразие","Комфорт","Без странностей","Время и комментарий"])
            for name in NAMES:
                for mode in ("A — Импакт", "B — Пилот"):
                    w.writerow([name, mode] + [""]*6)
    for i in (0,2,3):
        path = root/(NAMES[i]+".txt")
        if not path.exists():
            path.write_text("""# Секунды от начала или М:СС.ммм. Ставь метки независимо от света.
# В каждом отрезке укажи все доли подряд, включая слабые. Не размечай паузы как биты.
# Пример формата (вымышленные числа)
# beats 0:12.300 12.800 13.300 13.800
# event 1:05.200 drop
# Два или три отрезка по 16–32 доли, каждый на своей строке.
# Добавь 3–5 событий с типом quiet, verse, build, drop, breakdown или impact.
beats
beats
event
event
event
""")

if __name__ == "__main__":
    forms()
