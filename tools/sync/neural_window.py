#!/usr/bin/python3 -B
"""GTK front end to the same isolated analyzer used by neural.sh."""
from pathlib import Path
import subprocess
import sys
import threading

import gi
gi.require_version("Gtk","4.0")
from gi.repository import GLib, Gtk, Gdk
from pilot_forms import NAMES
from neural_map import HOME

SCRIPT = Path(__file__).resolve().with_name("neural.sh")
INSTALLED = HOME/"venv"/"installed"


def commands(tracks,backend,check_only,installed):
    if not tracks or any(i not in range(1,len(NAMES)+1) for i in tracks):
        raise ValueError("Выбери хотя бы один трек")
    numbers=list(map(str,tracks))
    yield [str(SCRIPT),"check",*numbers]
    if not check_only:
        if not installed:
            yield [str(SCRIPT),"install",backend]
        yield [str(SCRIPT),"analyze",*numbers,"--device","cpu" if backend=="cpu" else "cuda"]


def detect():
    try:
        p=subprocess.run(["nvidia-smi","--query-gpu=name","--format=csv,noheader"],
                         capture_output=True,text=True,timeout=5)
        if p.returncode==0 and p.stdout.strip():
            return p.stdout.strip().splitlines()[0]
    except (OSError,subprocess.TimeoutExpired):
        pass
    return None


class Panel:
    def __init__(self,app):
        self.window=Gtk.ApplicationWindow(application=app,title="RGB Light AI")
        self.window.set_default_size(620,610)
        box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=10)
        for side in ('top','bottom','start','end'):
            getattr(box,'set_margin_'+side)(20)
        self.window.set_child(box)
        def label(text):
            w=Gtk.Label(label=text,xalign=0,wrap=True)
            box.append(w)
            return w
        label("Анализ выбранных треков").add_css_class("title-1")
        label("All-In-One  ·  Demucs  ·  ADTOF").add_css_class("dim-label")
        self.list=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=2)
        box.append(self.list)
        self.checks=[]
        for i,name in enumerate(NAMES,1):
            button=Gtk.CheckButton(label=f"{i}   {name}")
            button.set_active(i==5)
            self.list.append(button)
            self.checks.append(button)
        self.gpu=label("Проверяю видеокарту…")
        self.cpu=Gtk.CheckButton(label="Использовать процессор (CPU)")
        box.append(self.cpu)
        self.note=label("При первом анализе загрузятся программы и модели. Резерв до 15 ГиБ. Проверка файлов ничего не устанавливает.")
        self.note.add_css_class("dim-label")
        row=Gtk.Box(spacing=10)
        box.append(row)
        self.buttons=[]
        for title,only in (("Проверить файлы",True),("Начать анализ",False)):
            btn=Gtk.Button(label=title)
            btn.connect("clicked",self.run,only)
            row.append(btn)
            self.buttons.append(btn)
        self.buttons[1].add_css_class("suggested-action")
        self.buttons[1].set_sensitive(False)
        self.cpu.set_sensitive(False)
        self.status=label("Выбери треки. Исходные файлы не изменятся.")
        scroll=Gtk.ScrolledWindow(vexpand=True,min_content_height=105)
        self.view=Gtk.TextView(editable=False,monospace=True,wrap_mode=Gtk.WrapMode.WORD_CHAR)
        scroll.set_child(self.view)
        box.append(scroll)
        self.busy=False
        self.detected=False
        self.can_choose=False
        self.window.connect("close-request",self.close)
        self.window.present()
        threading.Thread(target=lambda:GLib.idle_add(self.configure,detect()),daemon=True).start()

    def configure(self,gpu):
        self.detected=True
        self.gpu.set_text("NVIDIA · "+gpu if gpu else "NVIDIA недоступна. Доступен анализ на CPU.")
        self.cpu.set_active(not gpu or (INSTALLED.exists() and INSTALLED.read_text().strip()=="cpu"))
        self.can_choose=bool(gpu)
        self.refresh()

    def refresh(self):
        self.list.set_sensitive(not self.busy)
        self.buttons[0].set_sensitive(not self.busy)
        self.buttons[1].set_sensitive(self.detected and not self.busy)
        self.cpu.set_sensitive(self.detected and self.can_choose and not self.busy)
        if INSTALLED.exists():
            self.note.set_text("Окружение установлено. Готовые карты той же версии пропускаются.")
            if INSTALLED.read_text().strip()=="cpu":
                self.cpu.set_active(True)
                self.cpu.set_sensitive(False)
        else:
            self.buttons[1].set_label("Установить и запустить")

    def close(self,*args):
        if self.busy:
            self.status.set_text("Дождись завершения задачи. Окно можно свернуть.")
        return self.busy

    def append(self,line):
        buf=self.view.get_buffer()
        buf.insert(buf.get_end_iter(),line)
        if buf.get_line_count()>400:
            buf.delete(buf.get_start_iter(),buf.get_iter_at_line(100)[1])
        self.view.scroll_to_iter(buf.get_end_iter(),0,False,0,0)

    def run(self,button,check_only):
        tracks=[i for i,w in enumerate(self.checks,1) if w.get_active()]
        if not tracks:
            self.status.set_text("Выбери хотя бы один трек.")
            return
        backend="cpu" if self.cpu.get_active() else "cu128"
        cmds=list(commands(tracks,backend,check_only,INSTALLED.exists()))
        self.view.get_buffer().set_text("")
        self.busy=True
        self.refresh()
        self.status.set_text("Проверка файлов…" if check_only else "Выполняется анализ. Подробности ниже.")
        threading.Thread(target=self.execute,args=(cmds,check_only),daemon=True).start()

    def execute(self,cmds,check_only):
        try:
            with (HOME/"last-run.log").open("w",buffering=1) as log:
                for cmd in cmds:
                    with subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                                          stderr=subprocess.STDOUT,text=True,errors="replace") as proc:
                        for line in proc.stdout:
                            log.write(line)
                            GLib.idle_add(self.append,line)
                        if proc.wait():
                            raise RuntimeError(f"Ошибка на этапе {cmd[1]}. Код {proc.returncode}.")
            result="Файлы проверены." if check_only else "Готово. Запусти трек и нажми C в плеере."
        except Exception as exc:
            result=str(exc)
        GLib.idle_add(self.done,result)

    def done(self,message):
        self.busy=False
        self.status.set_text(message)
        self.refresh()
        self.buttons[1].set_label("Начать анализ" if INSTALLED.exists() else "Установить и запустить")


def main():
    HOME.mkdir(exist_ok=True,parents=True)
    if Gdk.Display.get_default() is None:
        raise RuntimeError("GTK не видит графический сеанс")
    app=Gtk.Application(application_id="local.rgb.Light.Analysis")
    app.failed=False
    def activate(app):
        if app.get_windows():
            app.get_windows()[0].present()
        else:
            try:
                app.panel=Panel(app)
            except Exception:
                import traceback
                traceback.print_exc()
                app.failed=True
                app.quit()
    app.connect("activate",activate)
    status=app.run([sys.argv[0]])
    return 1 if app.failed else status


if __name__=="__main__":
    sys.exit(main())
