"""Tkinter minimale per provare la logica della finestra dove manca tkinter o uno schermo (CR1).

Non disegna niente: tiene solo lo stato che gui.py legge e scrive (variabili, elenchi, testo,
opzioni dei widget). Serve solo se tkinter reale non e' utilizzabile; sulla macchina di sviluppo
i test della finestra usano tkinter vero.
"""
import types


class StringVar:
    def __init__(self, master=None, value=""):
        self._value = value

    def get(self):
        return self._value

    def set(self, value):
        self._value = value


class Widget:
    def __init__(self, master=None, **options):
        self.options = dict(options)
        self.master = master
        self.bindings = {}

    def configure(self, **options):
        self.options.update(options)

    config = configure

    def cget(self, name):
        return self.options.get(name)

    def __getitem__(self, name):
        return self.options.get(name)

    def bind(self, sequence, callback):
        self.bindings[sequence] = callback

    def __getattr__(self, name):                     # pack, grid, columnconfigure, rowconfigure, ...
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *args, **kwargs: None


class Listbox(Widget):
    def __init__(self, master=None, **options):
        super().__init__(master, **options)
        self.items = []
        self.selection = ()

    def insert(self, index, value):
        self.items.append(value)

    def delete(self, first, last=None):
        self.items.clear()
        self.selection = ()

    def get(self, first, last=None):
        if last is None:
            return self.items[first]
        return tuple(self.items[(0 if first == 0 else first):] if last == "end" else self.items[first:last + 1])

    def curselection(self):
        return self.selection

    def select(self, *indexes):                       # solo per i test
        self.selection = tuple(indexes)


class Text(Widget):
    def __init__(self, master=None, **options):
        super().__init__(master, **options)
        self.content = ""

    def insert(self, index, text):
        self.content += text

    def delete(self, first, last=None):
        self.content = ""

    def see(self, index):
        pass


class Treeview(Widget):
    def __init__(self, master=None, **options):
        super().__init__(master, **options)
        self.rows = []
        self.headings = {}

    def delete(self, *items):
        self.rows.clear()

    def get_children(self):
        return list(range(len(self.rows)))

    def heading(self, column, text=None):
        self.headings[column] = text

    def column(self, column, **options):
        pass

    def insert(self, parent, index, values=()):
        self.rows.append(tuple(values))


class Tk(Widget):
    def __init__(self):
        super().__init__()
        self.title_text = None
        self.afters = {}
        self._next_id = 0
        self.destroyed = False

    def title(self, text):
        self.title_text = text

    def protocol(self, name, callback):
        self.bindings[name] = callback

    def after(self, ms, callback):
        self._next_id += 1
        self.afters[self._next_id] = callback
        return self._next_id

    def after_cancel(self, after_id):
        self.afters.pop(after_id, None)

    def destroy(self):
        self.destroyed = True

    def mainloop(self):
        pass

    def run_after(self):                              # solo per i test: esegue le chiamate in attesa
        pending, self.afters = list(self.afters.values()), {}
        for callback in pending:
            callback()


def build_modules():
    tk = types.ModuleType("tkinter")
    ttk = types.ModuleType("tkinter.ttk")
    dialog = types.ModuleType("tkinter.filedialog")
    tk.Tk, tk.StringVar, tk.Listbox, tk.Text = Tk, StringVar, Listbox, Text
    tk.TclError = type("TclError", (Exception,), {})
    for name in ("Frame", "Label", "Button", "Entry", "Combobox", "Notebook", "LabelFrame", "Scrollbar"):
        setattr(ttk, name, type(name, (Widget,), {}))
    ttk.Frame.add = lambda self, child, **kwargs: None
    ttk.Notebook.add = lambda self, child, **kwargs: None
    ttk.Treeview = Treeview
    dialog.askopenfilename = lambda **kwargs: ""
    dialog.askdirectory = lambda **kwargs: ""
    tk.ttk, tk.filedialog = ttk, dialog
    return {"tkinter": tk, "tkinter.ttk": ttk, "tkinter.filedialog": dialog}
