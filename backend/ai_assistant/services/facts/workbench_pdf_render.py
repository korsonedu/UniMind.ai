"""Bounded page images for workbench ingestion and vision extraction."""

import base64
from contextlib import contextmanager
from io import BytesIO
from threading import RLock

import pypdfium2
from PIL import Image, ImageOps

# PDFium cannot be called from multiple threads at once, even for separate documents.
_pdfium_lock = RLock()
IMAGE_FORMATS = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.webp': 'WEBP'}
VISION_MAX_EDGE = 1600


@contextmanager
def open_pdf(file):
    with _pdfium_lock:
        document = pypdfium2.PdfDocument(file)
    try:
        yield document
    finally:
        with _pdfium_lock:
            document.close()


def _render_page(document, page_number, max_edge):
    if not 1 <= page_number:
        raise ValueError('PDF 页码必须从 1 开始。')
    with _pdfium_lock:
        page = document[page_number - 1]
        try:
            scale = min(2.0, max_edge / max(page.get_size()))
            bitmap = page.render(scale=scale, rev_byteorder=True)
            try:
                return bitmap.to_pil().convert('RGB')
            finally:
                bitmap.close()
        finally:
            page.close()


def _png_bytes(image):
    output = BytesIO()
    image.save(output, format='PNG')
    return output.getvalue()


def render_pdf_page(file, page_number):
    with open_pdf(file) as document, _render_page(document, page_number, VISION_MAX_EDGE) as image:
        return _png_bytes(image)


def pdf_page_has_visual_content(document, page_number):
    with _render_page(document, page_number, 400) as image:
        return min(low for low, _ in image.getextrema()) < 245


def _load_image(file, expected_format):
    image = Image.open(file, formats=[expected_format])
    try:
        image.load()
    except Exception:
        image.close()
        raise
    return image


def uploaded_image_dimensions(file, expected_format):
    with _load_image(file, expected_format) as image:
        return image.size


def load_uploaded_image(file, expected_format):
    with _load_image(file, expected_format) as image:
        with ImageOps.exif_transpose(image) as oriented:
            oriented.thumbnail((VISION_MAX_EDGE, VISION_MAX_EDGE), Image.Resampling.LANCZOS)
            if 'A' in oriented.getbands() or 'transparency' in oriented.info:
                with oriented.convert('RGBA') as rgba, Image.new('RGB', rgba.size, 'white') as rgb:
                    rgb.paste(rgba, mask=rgba.getchannel('A'))
                    return _png_bytes(rgb)
            with oriented.convert('RGB') as rgb:
                return _png_bytes(rgb)


def image_data_uri(png):
    return 'data:image/png;base64,' + base64.b64encode(png).decode('ascii')


def crop_page_figure(png, bbox):
    if (not isinstance(bbox, (list, tuple)) or len(bbox) != 4
            or any(type(value) not in (int, float) or not 0 <= value <= 1000 for value in bbox)):
        return png
    top, left, bottom, right = bbox
    if not (top < bottom and left < right):
        return png
    with Image.open(BytesIO(png)) as image:
        width, height = image.size
        box = (round(left * width / 1000), round(top * height / 1000),
               round(right * width / 1000), round(bottom * height / 1000))
        if box[0] >= box[2] or box[1] >= box[3]:
            return png
        with image.crop(box) as figure:
            return _png_bytes(figure)
