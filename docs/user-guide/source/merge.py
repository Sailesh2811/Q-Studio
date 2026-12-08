from pypdf import PdfReader, PdfWriter
body, cover = PdfReader("body.pdf"), PdfReader("cover.pdf")
w = PdfWriter(); w.add_page(cover.pages[0])
for pg in body.pages[1:]: w.add_page(pg)
w.add_metadata({"/Title": "Qaulium Studio User Guide", "/Author": "Qaulium AI", "/Subject": "Qaulium Studio 0.9.0 beta 1, desktop edition"})
w.write("guide.pdf"); print(len(w.pages), "pages")
