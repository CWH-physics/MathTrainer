from PIL import Image, ImageDraw

from mathtrainer.capture import crop_to_page


def test_crop_finds_white_page_on_cream_background():
    # Mimics the reMarkable Screen Share window: cream app background, black frame, pure-white page.
    img = Image.new("RGB", (3840, 2060), (249, 246, 241))
    d = ImageDraw.Draw(img)
    d.text((40, 40), "reMarkable", fill=(30, 30, 30))
    d.rectangle((1146, 6, 2690, 2056), outline=(0, 0, 0), width=4, fill=(255, 255, 255))
    d.line((1400, 400, 2400, 400), fill=(0, 0, 0), width=5)  # "handwriting"
    page = crop_to_page(img, (0, 0, 0, 0))
    assert abs(page.width - 1536) < 24 and abs(page.height - 2042) < 24


def test_crop_keeps_image_when_no_page():
    img = Image.new("RGB", (800, 600), (30, 30, 30))
    assert crop_to_page(img, (0, 0, 0, 0)).size == (800, 600)
