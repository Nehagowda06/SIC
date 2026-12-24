"""Full-screen alert window. Started by outputs.Screen, never on its own.

Reads commands on stdin: "alarm <text>" and "quiet". While the alarm is on the
window cannot be closed. After "quiet" a person closes it with the button.
"""

from __future__ import annotations

import queue
import sys
import threading
import tkinter as tk


def main() -> None:
    commands: queue.Queue[str | None] = queue.Queue()

    def pump() -> None:
        for line in sys.stdin:
            commands.put(line.rstrip("\n"))
        commands.put(None)  # the edge process has gone

    threading.Thread(target=pump, daemon=True).start()

    root = tk.Tk()
    root.title("Gas or smoke sensor alert")
    root.configure(bg="#B3261E")
    if "--windowed" in sys.argv:
        root.geometry("900x500")
    else:
        root.attributes("-fullscreen", True)
        root.attributes("-topmost", True)

    message = tk.Label(root, bg="#B3261E", fg="white", font=("", 32, "bold"), wraplength=1000, justify="left")
    message.pack(expand=True, padx=60, pady=30)
    status = tk.Label(root, bg="#B3261E", fg="white", font=("", 18))
    status.pack(pady=10)
    button = tk.Button(root, text="I have seen this", font=("", 20), command=root.destroy, state="disabled")
    button.pack(pady=40)

    can_close = False
    root.protocol("WM_DELETE_WINDOW", lambda: root.destroy() if can_close else None)
    root.bind("<Configure>", lambda e: message.configure(wraplength=max(300, root.winfo_width() - 120)))

    def poll() -> None:
        nonlocal can_close
        while not commands.empty():
            c = commands.get()
            if c is None:
                can_close = True
                status.configure(text="Monitoring has stopped. The state of the room is unknown.")
            elif c.startswith("alarm "):
                can_close = False
                message.configure(text=c.removeprefix("alarm "))
                status.configure(text="The sensor response is still elevated.")
            elif c == "quiet":
                can_close = True
                status.configure(text="Readings are quiet again. This does not mean the room is safe.")
            button.configure(state="normal" if can_close else "disabled")
        root.after(200, poll)

    poll()
    root.mainloop()


if __name__ == "__main__":
    main()
