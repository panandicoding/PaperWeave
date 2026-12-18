"""Windowed Windows launcher. Runtime data must never live in the program directory."""
import argparse
import os
from pathlib import Path
import sys
import tempfile
import threading
import webbrowser


def smoke(data):
    os.environ.update(PAPERWEAVE_DATA=data, PAPERWEAVE_NO_BROWSER="1")
    import app
    import pymupdf
    from docx import Document
    from io import BytesIO
    with app.app.test_client() as client:
        assert client.get("/").status_code == 200
        assert client.get("/static/js/snapshots.js").status_code == 200
        papers = client.get("/api/papers").get_json()["papers"]
        path = "/api/papers/" + papers[0]["id"] + "/export?lang=bi&format="
        Document(BytesIO(client.get(path + "docx&tracked=1").data))
        with pymupdf.open(stream=client.get(path + "pdf").data, filetype="pdf") as pdf:
            assert len(pdf) > 0


def main():
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    if sys.stdout is None:
        sys.stdout = sys.stderr
    args = argparse.ArgumentParser()
    args.add_argument("--smoke-test", action="store_true")
    if args.parse_args().smoke_test:
        with tempfile.TemporaryDirectory() as data:
            smoke(data)
        return
    from tkinter import Tk, Label, Button, Frame, messagebox, PhotoImage
    from werkzeug.serving import make_server
    from contextlib import closing
    import socket
    import ctypes

    home = Path(os.environ["LOCALAPPDATA"]) / "PaperWeave"
    os.environ.setdefault("PAPERWEAVE_DATA", str(home / "data"))
    ctypes.windll.kernel32.CreateMutexW.restype = ctypes.c_void_p
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\PaperWeaveDesktop")
    if mutex and ctypes.windll.kernel32.GetLastError() == 183:
        messagebox.showinfo("纸间 PaperWeave", "纸间已启动。请在任务栏选择纸间窗口，点击「打开工作台」。")
        return
    root = Tk()
    root.withdraw()
    try:
        import app
        with closing(socket.socket()) as probe:
            address = "127.0.0.1"
            for port in range(5180, 5200):
                try:
                    probe.bind((address, port))
                    break
                except OSError:
                    continue
            else:
                raise OSError("No available port")
        server = make_server(address, port, app.app, threaded=True)
    except (Exception, SystemExit):
        messagebox.showerror("纸间 PaperWeave", "无法启动。请检查本机端口和数据目录权限。")
        sys.exit(1)
    url = f"http://{address}:{server.server_port}/"
    root.title("纸间 PaperWeave")
    root.configure(bg="white", padx=26, pady=22)
    root.resizable(False, False)
    icon = PhotoImage(file=str(app.ROOT / "extension" / "48.png"))
    root.iconphoto(True, icon)
    Label(root, text="  纸间  PaperWeave", image=icon, compound="left", bg="white", fg="#333057",
          font=("Microsoft YaHei", 16, "bold")).pack(anchor="w")
    Label(root, text=f"本机服务运行中   ·   {url}", bg="white", fg="#5b5979",
          font=("Microsoft YaHei", 10)).pack(pady=(16, 12))
    actions = Frame(root, bg="white")
    actions.pack(fill="x")
    for label, command, color, fg in (
        ("打开工作台", lambda: webbrowser.open(url), "#6455db", "white"),
        ("数据目录", lambda: os.startfile(str(app.DATA_DIR)), "#f0efff", "#5145b3"),
    ):
        Button(actions, text=label, command=command, bg=color, fg=fg, relief="flat", padx=12, pady=6,
               font=("Microsoft YaHei", 10)).pack(side="left", expand=True, fill="x", padx=3)
    Label(root, text="使用期间请最小化此窗口，退出前请先保存稿件。", bg="white",
          fg="#65647c", font=("Microsoft YaHei", 9)).pack(pady=(15, 0))

    def close():
        if messagebox.askokcancel("退出纸间", "将停止本地服务和正在进行的翻译。确认已保存并退出？"):
            server.shutdown()
            server.server_close()
            root.destroy()
    root.protocol("WM_DELETE_WINDOW", close)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root.deiconify()
    root.after(400, lambda: webbrowser.open(url))
    root.mainloop()


if __name__ == "__main__":
    main()
