"""Exercise the case workflow through the desktop event loop."""
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from threading import Event
from unittest.mock import patch

from reportlab.pdfgen import canvas
from desktop_app import DesktopApp


def main():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        source, output = root / 'input', root / 'output'
        source.mkdir()
        output.mkdir()
        document = canvas.Canvas(str(source / 'one.pdf'))
        document.drawString(50, 700, 'Document for desktop workflow test')
        document.save()
        app = DesktopApp()
        try:
            app.update()
            assert app.case_run.winfo_ismapped()
            app.set_page_progress(app.case_progress, app.case_status, (2, 4, 'Recognizing page 3 of 4'))
            assert '2/4 pages (50%)' in app.case_status.get()
            assert float(app.case_progress['value']) == 2
            app.case_name.set('Desktop test')
            app.case_input.set(str(source))
            app.case_output.set(str(output))
            app.case_preset.set('Just join the files')
            app.apply_preset()
            assert not app.case_steps['ocr'].get() and not app.case_steps['stamp'].get()
            with patch('desktop_app.messagebox.showinfo') as info, patch('desktop_app.messagebox.showerror') as error:
                app.case_run.invoke()
                deadline = monotonic() + 30
                while app.busy and monotonic() < deadline:
                    app.update()
                    sleep(0.05)
                assert not app.busy, 'Desktop job did not finish'
                assert not error.called, error.call_args
                assert info.called and app.case_results[0].is_file()
                assert not app.case_open.instate(['disabled'])
                release = Event()
                app.values['workers'].set('3')
                def fake_prepare(options, stage, pages):
                    assert options.workers == 3
                    stage('Making scans searchable (OCR)')
                    pages(1, 4, 'Recognizing page 2 of 4')
                    assert release.wait(10)
                    return app.case_results, []
                with patch('desktop_app.prepare_case', side_effect=fake_prepare):
                    app.case_run.invoke()
                    deadline = monotonic() + 5
                    while '1/4 pages (25%)' not in app.case_status.get() and monotonic() < deadline:
                        app.update()
                        sleep(0.05)
                    assert '1/4 pages (25%)' in app.case_status.get()
                    assert app.busy and float(app.case_progress['value']) == 1
                    release.set()
                    deadline = monotonic() + 10
                    while app.busy and monotonic() < deadline:
                        app.update()
                        sleep(0.05)
                    assert not app.busy and not error.called
        finally:
            app.destroy()
    print('PASS: desktop case preset, background execution, completion and results')


if __name__ == '__main__':
    main()
