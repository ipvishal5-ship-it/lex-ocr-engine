"""Local desktop test interface for the experimental PDF workflow."""
from __future__ import annotations

import os
from pathlib import Path
import queue
import shutil
import threading
from time import monotonic
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from ocr_prototype import DEFAULT_DESKTOP_WORKERS, MAX_OCR_WORKERS, PageProgress, convert
from pdf_workflow import compact, compress, cover, merge, paginate, split, stamp
from case_workflow import CaseOptions, collect_inputs, prepare_case

HERE = Path(__file__).resolve().parent
DEFAULT_TESSDATA = Path.home() / 'Documents' / 'Kairologic_lex' / 'ocr' / 'phase0' / 'tessdata'


def default_language(tessdata: Path = DEFAULT_TESSDATA) -> str:
    """English first, then whichever of Hindi and Marathi is in the language folder."""
    return '+'.join(['eng'] + [lang for lang in ('hin', 'mar') if (tessdata / f'{lang}.traineddata').is_file()])


DEFAULT_TESSERACT = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Tesseract-OCR' / 'tesseract.exe'
OPERATIONS = ('Merge', 'OCR', 'Compress', 'Page numbers', 'Stamp', 'Split', 'Cover', 'Compact')
DESCRIPTIONS = {
    'Merge': 'Join PDFs and images into one PDF. The list order is the page order.',
    'OCR': 'Turn scanned pages into selectable text. Pages that already have text are left untouched.',
    'Compress': 'Compress PDF content streams without changing image quality.',
    'Page numbers': 'Add a centered number at the bottom of every page.',
    'Stamp': 'Add a seal image to the selected pages.',
    'Split': 'Split the PDF into parts using a maximum page count.',
    'Cover': 'Add a simple title page at the front of a PDF.',
    'Compact': 'Remove unused resources and rewrite the PDF without resampling images.',
}


def run_operation(operation: str, inputs: list[Path], output: Path, options: dict, progress: PageProgress | None = None) -> list[Path]:
    """Run one operation and return the paths created; never overwrite inputs."""
    if not inputs:
        raise ValueError('Choose at least one input file.')
    if any(not path.is_file() for path in inputs):
        raise ValueError('An input file no longer exists.')
    if operation != 'Merge' and len(inputs) != 1:
        raise ValueError('Choose exactly one input file for this tool.')
    source = inputs[0]
    if operation == 'OCR':
        convert(source, output, options['tesseract'], options['language'], int(options['dpi']),
                Path(options['tessdata']) if options['tessdata'].strip() else None,
                page_timeout=int(options.get('page_timeout', '600')), progress=progress,
                workers=int(options.get('workers', '1')))
    elif operation == 'Merge':
        merge(inputs, output)
    elif operation == 'Split':
        return split(source, output, int(options['pages_per_part']))
    elif operation == 'Cover':
        cover(source, output, options['title'])
    elif operation == 'Page numbers':
        paginate(source, output, int(options['start']))
    elif operation == 'Stamp':
        numbers = [int(n.strip()) for n in options['stamp_pages'].split(',')]
        stamp(source, output, Path(options['stamp_image']), numbers)
    elif operation == 'Compact':
        compact(source, output)
    elif operation == 'Compress':
        compress(source, output)
    else:
        raise ValueError('Unknown operation.')
    return [output]


class DesktopApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('KattyVision | OCR rebuild test')
        self.geometry('1100x680')
        self.minsize(760, 620)
        self.configure(bg='#f3f5f9')
        self.inputs: list[Path] = []
        self.results: list[Path] = []
        self.events: queue.Queue = queue.Queue()
        self.busy = False
        self.started_at = None
        self.elapsed_text = tk.StringVar(value='')
        self.case_events: queue.Queue = queue.Queue()
        self.case_name = tk.StringVar()
        self.case_input = tk.StringVar()
        self.case_output = tk.StringVar(value=str(HERE.parent))
        self.case_seal = tk.StringVar()
        self.case_preset = tk.StringVar(value='Ready to file')
        self.case_pages = tk.StringVar(value='42')
        self.case_limit = tk.StringVar(value='4.5')
        self.case_status = tk.StringVar(value='Choose your folders and review the selected steps.')
        self.case_steps = {key: tk.BooleanVar(value=value) for key, value in {
            'ocr': True, 'cover': False, 'paginate': True, 'stamp': True, 'split': True, 'compact': True}.items()}
        self.case_results: list[Path] = []
        self.operation = tk.StringVar(value='OCR')
        self.output = tk.StringVar()
        self.values = {
            'tesseract': tk.StringVar(value=str(DEFAULT_TESSERACT) if DEFAULT_TESSERACT.exists() else (shutil.which('tesseract') or 'tesseract')),
            'tessdata': tk.StringVar(value=str(DEFAULT_TESSDATA) if DEFAULT_TESSDATA.is_dir() else ''),
            'language': tk.StringVar(value=default_language()),
            'dpi': tk.StringVar(value='300'), 'pages_per_part': tk.StringVar(value='10'),
            'page_timeout': tk.StringVar(value='600'),
            'workers': tk.StringVar(value=str(DEFAULT_DESKTOP_WORKERS)),
            'title': tk.StringVar(value='Case Documents'), 'start': tk.StringVar(value='1'),
            'stamp_image': tk.StringVar(), 'stamp_pages': tk.StringVar(value='1'),
        }
        self.status = tk.StringVar(value='Ready. Select a tool and choose your files.')
        self.build_ui()
        self.operation.trace_add('write', self.change_operation)
        self.change_operation()
        self.protocol('WM_DELETE_WINDOW', self.close_app)
        self.after(150, self.poll_events)
        self.after(150, self.poll_case_events)
        self.after(1000, self.update_elapsed)

    def build_ui(self):
        style = ttk.Style(self)
        style.theme_use('clam')
        style.configure('TFrame', background='#ffffff')
        style.configure('TLabel', background='#ffffff', foreground='#233148', font=('Segoe UI', 10))
        style.configure('TButton', font=('Segoe UI', 10), padding=(9, 4))
        style.configure('Accent.TButton', background='#2458d3', foreground='white', font=('Segoe UI', 10, 'bold'))
        style.map('Accent.TButton', background=[('active', '#1945ab'), ('disabled', '#a9b7d6')])
        style.configure('TNotebook', background='#f3f6fb', borderwidth=0)
        style.configure('TNotebook.Tab', padding=(14, 8), font=('Segoe UI', 10, 'bold'))
        style.map('TNotebook.Tab', background=[('selected', '#e8f2ff')], foreground=[('selected', '#075cba')])
        header = tk.Frame(self, bg='white', padx=24, pady=12)
        header.pack(fill='x')
        brand = tk.Frame(header, bg='white')
        brand.pack(side='left', anchor='w')
        self.logo_image = None
        try:
            from PIL import Image, ImageTk
            logo = Path.home() / 'Documents' / 'Kairologic_lex' / 'ocr' / 'brand' / 'kattyvissionfull.png'
            with Image.open(logo) as source:
                image = source.convert('RGBA')
                bounds = image.getchannel('A').point(lambda a: 255 if a > 10 else 0).getbbox()
                if bounds:
                    image = image.crop(bounds)
                image.thumbnail((280, 48))
                self.logo_image = ImageTk.PhotoImage(image, master=self)
        except (OSError, tk.TclError):
            pass
        tk.Label(brand, image=self.logo_image, text='' if self.logo_image else 'KattyVision', bg='white', fg='#12233d', font=('Segoe UI', 20, 'bold')).pack(anchor='w')
        tk.Label(brand, text='Less paperwork. More peace of mind.', bg='white', fg='#5d6b82', font=('Segoe UI', 10)).pack(anchor='w')
        tk.Label(header, text='YOUR PDF WORKSPACE\nLocal files. Just on your device.', bg='white', fg='#5d6b82', justify='right', font=('Segoe UI', 9)).pack(side='right')
        workspace = ttk.Notebook(self)
        workspace.pack(fill='both', expand=True, padx=8, pady=8)
        automation = ttk.Frame(workspace, padding=8)
        tools = ttk.Frame(workspace, padding=10)
        settings = ttk.Frame(workspace, padding=24)
        preview = ttk.Frame(workspace, padding=24)
        workspace.add(automation, text='  Prepare a case  ')
        workspace.add(tools, text='  PDF tools  ')
        workspace.add(settings, text='  Settings  ')
        workspace.add(preview, text='  Preview  ')
        workspace.select(automation)
        self.build_automation(automation)
        ttk.Label(settings, text='Settings', font=('Segoe UI', 16, 'bold')).pack(anchor='w')
        ttk.Label(settings, text='OCR language, DPI and Tesseract paths can be set on the OCR tool page. Settings are not saved between sessions yet.', wraplength=760).pack(anchor='w', pady=14)
        ttk.Label(preview, text='Preview', font=('Segoe UI', 16, 'bold')).pack(anchor='w')
        ttk.Label(preview, text='The original in-app page preview has not been rebuilt yet. After running a tool, choose Open result to view the PDF.', wraplength=760).pack(anchor='w', pady=14)
        nav = ttk.Frame(tools)
        nav.pack(fill='x')
        self.tool_buttons = {}
        for operation in OPERATIONS:
            label = {'OCR': 'OCR', 'Stamp': 'Bank seal', 'Split': 'Split'}.get(operation, operation)
            button = tk.Button(nav, text=label, relief='flat', bd=0, padx=10, pady=8,
                               font=('Segoe UI', 9, 'bold'), command=lambda name=operation: self.operation.set(name))
            button.pack(side='left')
            self.tool_buttons[operation] = button
        body = ttk.Frame(tools, padding=8)
        body.pack(fill='both', expand=True, pady=(8, 0))
        self.tool_title = ttk.Label(body, font=('Segoe UI', 14, 'bold'))
        self.tool_title.pack(anchor='w')
        self.tool_description = ttk.Label(body, wraplength=900, foreground='#5d6b82')
        self.tool_description.pack(anchor='w', pady=(3, 0))
        ttk.Label(body, text='Input files', font=('Segoe UI', 11, 'bold')).pack(anchor='w', pady=(7, 3))
        files = ttk.Frame(body)
        files.pack(fill='x')
        self.file_list = tk.Listbox(files, height=3, font=('Segoe UI', 10), selectmode='single', relief='solid', bd=1)
        self.file_list.pack(fill='x')
        actions = ttk.Frame(files)
        actions.pack(fill='x', pady=(3, 0))
        ttk.Button(actions, text='Choose files', command=self.choose_inputs).pack(side='left')
        ttk.Button(actions, text='Remove', command=self.remove_input).pack(side='left', padx=4)
        ttk.Button(actions, text='Move up', command=lambda: self.move_input(-1)).pack(side='left')
        ttk.Button(actions, text='Move down', command=lambda: self.move_input(1)).pack(side='left', padx=4)
        self.options_frame = ttk.Frame(body)
        self.options_frame.pack(fill='x', pady=(4, 0))
        output_row = ttk.Frame(body)
        output_row.pack(fill='x', pady=(4, 0))
        self.output_label = ttk.Label(output_row, text='Save as', width=16)
        self.output_label.pack(side='left')
        ttk.Entry(output_row, textvariable=self.output).pack(side='left', fill='x', expand=True)
        ttk.Button(output_row, text='Browse', command=self.choose_output).pack(side='left', padx=(8, 0))
        controls = ttk.Frame(body)
        controls.pack(fill='x', pady=(6, 0))
        self.run_button = ttk.Button(controls, text='Run tool', style='Accent.TButton', command=self.start_job)
        self.run_button.pack(side='left')
        self.open_button = ttk.Button(controls, text='Open result', command=self.open_result, state='disabled')
        self.open_button.pack(side='left', padx=8)
        self.progress = ttk.Progressbar(controls, mode='indeterminate', length=160)
        self.progress.pack(side='right')
        ttk.Label(body, textvariable=self.elapsed_text).pack(anchor='w')
        ttk.Label(body, textvariable=self.status, wraplength=820).pack(anchor='w', pady=(5, 0))
        ttk.Label(body, text='Experimental build • outputs are saved as new files • documents stay on this computer',
                  foreground='#63738d').pack(side='bottom', anchor='w', pady=(12, 0))

    def build_automation(self, parent):
        documents = ttk.LabelFrame(parent, text='  01   Your documents  ', padding=7)
        documents.pack(fill='x')
        documents.columnconfigure(1, weight=1)
        for row, (label, variable) in enumerate((('Case name', self.case_name), ('Documents folder', self.case_input), ('Save results in', self.case_output))):
            ttk.Label(documents, text=label, width=17).grid(row=row, column=0, sticky='w', pady=2)
            ttk.Entry(documents, textvariable=variable).grid(row=row, column=1, sticky='ew', pady=2)
            if row:
                ttk.Button(documents, text='Browse folder', command=lambda v=variable: self.pick_case_folder(v)).grid(row=row, column=2, padx=(8, 0))
        options = ttk.LabelFrame(parent, text='  02   Make it yours  ', padding=7)
        options.pack(fill='x', pady=(6, 0))
        choices = ttk.Frame(options)
        choices.pack(fill='x')
        for label in ('Ready to file', 'Add title page', 'Just join the files', 'My own workflow'):
            ttk.Radiobutton(choices, text=label, value=label, variable=self.case_preset, command=self.apply_preset).pack(side='left', padx=(0, 10))
        steps = ttk.Frame(options)
        steps.pack(fill='x', pady=(4, 0))
        for key, label in (('ocr', 'OCR'), ('cover', 'Title page'), ('paginate', 'Page numbers'), ('stamp', 'Bank seal'), ('split', 'Split'), ('compact', 'Compact')):
            ttk.Checkbutton(steps, text=label, variable=self.case_steps[key], command=lambda: self.case_preset.set('My own workflow')).pack(side='left', padx=(0, 8))
        limits = ttk.Frame(options)
        limits.pack(fill='x', pady=(4, 0))
        ttk.Label(limits, text='Pages per part').pack(side='left')
        ttk.Entry(limits, textvariable=self.case_pages, width=5).pack(side='left', padx=5)
        ttk.Label(limits, text='Size limit (MB; 0 = none)').pack(side='left', padx=(12, 0))
        ttk.Entry(limits, textvariable=self.case_limit, width=5).pack(side='left', padx=5)
        self.ocr_runtime_options(options)
        seal = ttk.Frame(options)
        seal.pack(fill='x', pady=(4, 0))
        ttk.Label(seal, text='Bank seal image', width=17).pack(side='left')
        ttk.Entry(seal, textvariable=self.case_seal).pack(side='left', fill='x', expand=True)
        ttk.Button(seal, text='Browse', command=self.pick_case_seal).pack(side='left', padx=(8, 0))
        ttk.Label(options, text='Title page is not an index. Size limit requires Split; oversized single pages are rejected. OCR settings are on PDF tools.', foreground='#5d6b82', wraplength=930).pack(anchor='w', pady=(3, 0))
        ready = ttk.LabelFrame(parent, text='  03   Ready when you are  ', padding=7)
        ready.pack(fill='x', pady=(6, 0))
        actions = ttk.Frame(ready)
        actions.pack(fill='x')
        self.case_run = ttk.Button(actions, text='Run workflow  →', style='Accent.TButton', command=self.start_case)
        self.case_run.pack(side='left')
        self.case_open = ttk.Button(actions, text='Open results folder', command=self.open_case_results, state='disabled')
        self.case_open.pack(side='left', padx=8)
        self.case_progress = ttk.Progressbar(actions, mode='indeterminate', length=160)
        self.case_progress.pack(side='right')
        ttk.Label(ready, textvariable=self.case_status, wraplength=900).pack(anchor='w', pady=(5, 0))
        ttk.Label(ready, textvariable=self.elapsed_text).pack(anchor='w')

    def apply_preset(self):
        preset = self.case_preset.get()
        if preset == 'My own workflow':
            return
        selected = {
            'Ready to file': {'ocr', 'paginate', 'stamp', 'split', 'compact'},
            'Add title page': {'ocr', 'cover', 'paginate', 'stamp', 'split', 'compact'},
            'Just join the files': {'paginate', 'split', 'compact'},
        }[preset]
        for name, variable in self.case_steps.items():
            variable.set(name in selected)

    def pick_case_folder(self, variable):
        path = filedialog.askdirectory()
        if path:
            variable.set(path)
            if variable is self.case_input and not self.case_name.get().strip():
                self.case_name.set(Path(path).name)

    def pick_case_seal(self):
        path = filedialog.askopenfilename(title='Choose bank seal image', filetypes=[('Images', '*.png *.jpg *.jpeg *.tif *.tiff *.bmp'), ('All files', '*.*')])
        if path:
            self.case_seal.set(path)

    def start_case(self):
        if self.busy:
            return
        if not self.case_input.get().strip() or not self.case_output.get().strip():
            messagebox.showerror('Missing information', 'Choose your documents and results folders.')
            return
        try:
            options = CaseOptions(
                name=self.case_name.get(), input_dir=Path(self.case_input.get()), output_dir=Path(self.case_output.get()),
                **{key: variable.get() for key, variable in self.case_steps.items()},
                pages_per_part=int(self.case_pages.get()), max_mb=float(self.case_limit.get()),
                seal=Path(self.case_seal.get()) if self.case_seal.get().strip() else None,
                language=self.values['language'].get(), dpi=int(self.values['dpi'].get()),
                page_timeout=int(self.values['page_timeout'].get()),
                workers=int(self.values['workers'].get()),
                tesseract=self.values['tesseract'].get(),
                tessdata=Path(self.values['tessdata'].get()) if self.values['tessdata'].get().strip() else None)
        except ValueError as error:
            messagebox.showerror('Check settings', str(error))
            return
        self.busy = True
        self.started_at = monotonic()
        self.elapsed_text.set('Elapsed: 0:00')
        self.case_run.configure(state='disabled')
        self.run_button.configure(state='disabled')
        self.case_open.configure(state='disabled')
        self.set_indeterminate(self.case_progress)
        self.case_status.set('Preparing your case...')
        def worker():
            try:
                result = prepare_case(options, lambda status: self.case_events.put(('progress', status)),
                                      lambda done, total, message: self.case_events.put(('pages', (done, total, message))))
                self.case_events.put(('success', result))
            except Exception as error:
                self.case_events.put(('error', f'{type(error).__name__}: {error}'))
        threading.Thread(target=worker, daemon=True).start()

    def poll_case_events(self):
        try:
            kind, result = self.case_events.get_nowait()
        except queue.Empty:
            self.after(150, self.poll_case_events)
            return
        if kind == 'progress':
            self.set_indeterminate(self.case_progress)
            self.case_status.set(result)
        elif kind == 'pages':
            self.set_page_progress(self.case_progress, self.case_status, result)
        else:
            self.busy = False
            self.started_at = None
            self.case_progress.stop()
            self.case_run.configure(state='normal')
            self.run_button.configure(state='normal')
            if kind == 'success':
                self.case_results, warnings = result
                self.case_open.configure(state='normal')
                self.case_status.set(f'Finished: {len(self.case_results)} file(s). ' + ('Review warnings before use.' if warnings else 'Review pages and OCR before use.'))
                message = f'Created {len(self.case_results)} file(s) in:\n{self.case_results[0].parent}'
                if warnings:
                    message += '\n\n' + '\n'.join(warnings)
                messagebox.showinfo('Workflow finished', message)
            else:
                self.case_status.set('Workflow stopped. No completed result was published.')
                messagebox.showerror('Workflow could not complete', result)
        self.after(20 if not self.case_events.empty() else 150, self.poll_case_events)

    def open_case_results(self):
        if self.case_results:
            try:
                os.startfile(str(self.case_results[0].parent))
            except OSError as error:
                messagebox.showerror('Unable to open results', str(error))

    def update_elapsed(self):
        if self.started_at is not None:
            seconds = int(monotonic() - self.started_at)
            self.elapsed_text.set(f'Elapsed: {seconds // 60}:{seconds % 60:02d}')
        self.after(1000, self.update_elapsed)

    @staticmethod
    def set_indeterminate(bar):
        if str(bar['mode']) != 'indeterminate':
            bar.stop()
            bar.configure(mode='indeterminate')
        bar.start(12)

    @staticmethod
    def set_page_progress(bar, status, result):
        done, total, message = result
        if str(bar['mode']) != 'determinate':
            bar.stop()
            bar.configure(mode='determinate')
        bar.configure(maximum=max(total, 1), value=done)
        status.set(f'{message}  |  Current step: {done}/{total} pages ({done * 100 // max(total, 1)}%)')

    def option_row(self, label, key, browse=None):
        row = ttk.Frame(self.options_frame)
        row.pack(fill='x', pady=3)
        ttk.Label(row, text=label, width=16).pack(side='left')
        ttk.Entry(row, textvariable=self.values[key]).pack(side='left', fill='x', expand=True)
        if browse:
            ttk.Button(row, text='Browse', command=lambda: self.choose_option(key, browse)).pack(side='left', padx=(8, 0))

    def ocr_runtime_options(self, parent):
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=2)
        ttk.Label(row, text='OCR workers').pack(side='left')
        ttk.Combobox(row, textvariable=self.values['workers'],
                     values=tuple(range(1, MAX_OCR_WORKERS + 1)),
                     state='readonly', width=3).pack(side='left', padx=5)
        ttk.Label(row, text='OCR timeout per page (seconds)').pack(side='left', padx=(10, 0))
        ttk.Entry(row, textvariable=self.values['page_timeout'], width=5).pack(side='left', padx=5)

    def change_operation(self, *_):
        for child in self.options_frame.winfo_children():
            child.destroy()
        operation = self.operation.get()
        self.tool_title.configure(text={'OCR': 'OCR (make text searchable)', 'Stamp': 'Bank seal', 'Split': 'Split into several files'}.get(operation, operation))
        self.tool_description.configure(text=DESCRIPTIONS[operation])
        for name, button in self.tool_buttons.items():
            button.configure(bg='#e8f2ff' if name == operation else '#f5f8fc', fg='#075cba' if name == operation else '#12233d')
        if operation == 'OCR':
            for label, key, browse in [('Language', 'language', None), ('DPI', 'dpi', None),
                                       ('Tesseract', 'tesseract', 'file'), ('Language data', 'tessdata', 'directory')]:
                self.option_row(label, key, browse)
            self.ocr_runtime_options(self.options_frame)
        elif operation == 'Split':
            self.option_row('Pages per part', 'pages_per_part')
        elif operation == 'Cover':
            self.option_row('Cover title', 'title')
        elif operation == 'Page numbers':
            self.option_row('Start number', 'start')
        elif operation == 'Stamp':
            self.option_row('Stamp image', 'stamp_image', 'file')
            self.option_row('Pages (1,2,...)', 'stamp_pages')
        self.output_label.configure(text='Output folder' if operation == 'Split' else 'Save as')
        self.output.set('')
        self.status.set('Merge uses the order shown above.' if operation == 'Merge' else 'Choose an input file and output location.')

    def choose_inputs(self):
        paths = filedialog.askopenfilenames(title='Choose input files', filetypes=[('PDF and images', '*.pdf *.png *.jpg *.jpeg *.tif *.tiff'), ('All files', '*.*')])
        if paths:
            self.inputs = [Path(p) for p in paths]
            self.refresh_inputs()

    def refresh_inputs(self):
        self.file_list.delete(0, 'end')
        for path in self.inputs:
            self.file_list.insert('end', str(path))

    def remove_input(self):
        if self.file_list.curselection():
            self.inputs.pop(self.file_list.curselection()[0])
            self.refresh_inputs()

    def move_input(self, direction):
        if not self.file_list.curselection():
            return
        index = self.file_list.curselection()[0]
        target = index + direction
        if 0 <= target < len(self.inputs):
            self.inputs[index], self.inputs[target] = self.inputs[target], self.inputs[index]
            self.refresh_inputs()
            self.file_list.selection_set(target)

    def choose_option(self, key, kind):
        path = filedialog.askdirectory() if kind == 'directory' else filedialog.askopenfilename()
        if path:
            self.values[key].set(path)

    def choose_output(self):
        if self.operation.get() == 'Split':
            path = filedialog.askdirectory(title='Choose output folder')
        else:
            path = filedialog.asksaveasfilename(title='Choose a new output file', defaultextension='.pdf', filetypes=[('PDF', '*.pdf')], confirmoverwrite=False)
        if path:
            self.output.set(path)

    def start_job(self):
        if self.busy:
            return
        if not self.inputs or not self.output.get().strip():
            messagebox.showerror('Missing information', 'Choose input files and an output location.')
            return
        operation, inputs = self.operation.get(), self.inputs.copy()
        output = Path(self.output.get().strip())
        options = {key: value.get() for key, value in self.values.items()}
        self.busy = True
        self.started_at = monotonic()
        self.elapsed_text.set('Elapsed: 0:00')
        self.run_button.configure(state='disabled')
        self.case_run.configure(state='disabled')
        self.open_button.configure(state='disabled')
        self.set_indeterminate(self.progress)
        self.status.set(f'{operation} is running. Large documents can take several minutes.')

        def worker():
            try:
                self.events.put(('success', run_operation(operation, inputs, output, options,
                    lambda done, total, message: self.events.put(('pages', (done, total, message))))))
            except Exception as error:
                self.events.put(('error', f'{type(error).__name__}: {error}'))

        threading.Thread(target=worker, daemon=True).start()

    def poll_events(self):
        try:
            kind, result = self.events.get_nowait()
        except queue.Empty:
            self.after(20 if not self.events.empty() else 150, self.poll_events)
            return
        if kind == 'pages':
            self.set_page_progress(self.progress, self.status, result)
            self.after(20 if not self.events.empty() else 150, self.poll_events)
            return
        self.busy = False
        self.started_at = None
        self.progress.stop()
        self.run_button.configure(state='normal')
        self.case_run.configure(state='normal')
        if kind == 'success':
            self.results = result
            self.open_button.configure(state='normal')
            self.status.set(f'Finished. Created {len(result)} file(s): {result[0]}')
            messagebox.showinfo('Finished', f'Created {len(result)} file(s).\n\n{result[0]}')
        else:
            self.status.set('The tool could not complete. Check the details and try again.')
            messagebox.showerror('Unable to complete', result)
        self.after(20 if not self.events.empty() else 150, self.poll_events)

    def open_result(self):
        if self.results:
            try:
                os.startfile(str(self.results[0] if len(self.results) == 1 else self.results[0].parent))
            except OSError as error:
                messagebox.showerror('Unable to open result', str(error))

    def close_app(self):
        if self.busy:
            messagebox.showinfo('Please wait', 'A job is still running. Please wait for it to finish before closing.')
        else:
            self.destroy()


if __name__ == '__main__':
    DesktopApp().mainloop()
