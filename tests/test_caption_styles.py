"""Caption styles: each changes the look; 'custom' is exactly the caption settings; fonts ship with the app."""
from clipmind import captions
from clipmind.config import CaptionSettings
from clipmind.models import Word

WORDS = [Word(10.0, 10.3, ".wrench"), Word(10.4, 10.7, "yeah"), Word(10.8, 11.1, "bro")]


def style_line(ass: str) -> list[str]:
    return next(line for line in ass.splitlines() if line.startswith("Style: Cap,")).split(",")


def test_custom_is_the_settings_exactly():
    cfg = CaptionSettings(font="Liberation Sans", size=70)
    sl = style_line(captions.build_ass(WORDS, 9.0, 1080, 1920, cfg))
    assert sl[1:3] == ["Liberation Sans", "70"] and sl[15] == "1"          # outline border, not a box


def test_styles_set_font_size_box_and_pop():
    for name, st in captions.STYLES.items():
        if name == "custom":
            continue
        ass = captions.build_ass(WORDS, 9.0, 1080, 1920, CaptionSettings(style=name))
        sl = style_line(ass)
        assert sl[1] == st["font"] and sl[2] == str(st["size"])
        assert (sl[15] == "3") == bool(st.get("box"))
        assert (r"\t(0,100," in ass) == bool(st.get("pop"))
        assert (r"{\blur3}" in ass) == bool(st.get("glow"))
    # position and timing stay the user's
    a = captions.build_ass(WORDS, 9.0, 1080, 1920, CaptionSettings(style="clean", position_full=0.5))
    assert style_line(a)[21] == str(int(1920 * 0.5))


def test_every_style_font_is_bundled_with_its_licence():
    files = {p.name for p in captions.FONTS_DIR.iterdir()}
    stems = {"Anton": "Anton-Regular.ttf", "Bebas Neue": "BebasNeue-Regular.ttf",
             "Poppins ExtraBold": "Poppins-ExtraBold.ttf", "Poppins Bold": "Poppins-Bold.ttf"}
    for st in captions.STYLES.values():
        if "font" in st:
            assert stems[st["font"]] in files
    assert {"Anton-OFL.txt", "BebasNeue-OFL.txt", "Poppins-OFL.txt"} <= files


def test_leading_punctuation_is_dropped():
    ass = captions.build_ass(WORDS, 9.0, 1080, 1920, CaptionSettings(uppercase=False))
    assert ".wrench" not in ass and "wrench" in ass
