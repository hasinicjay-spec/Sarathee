"""Code 128 set B. The symbol patterns are the ISO/IEC 15417 set."""

PATTERNS = (
	"212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312", "132212", "221213",
	"221312", "231212", "112232", "122132", "122231", "113222", "123122", "123221", "223211", "221132",
	"221231", "213212", "223112", "312131", "311222", "321122", "321221", "312212", "322112", "322211",
	"212123", "212321", "232121", "111323", "131123", "131321", "112313", "132113", "132311", "211313",
	"231113", "231311", "112133", "112331", "132131", "113123", "113321", "133121", "313121", "211331",
	"231131", "213113", "213311", "213131", "311123", "311321", "331121", "312113", "312311", "332111",
	"314111", "221411", "431111", "111224", "111422", "121124", "121421", "141122", "141221", "112214",
	"112412", "122114", "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111",
	"111242", "121142", "121241", "114212", "124112", "124211", "411212", "421112", "421211", "212141",
	"214121", "412121", "111143", "111341", "131141", "114113", "114311", "411113", "411311", "113141",
	"114131", "311141", "411131", "211412", "211214", "211232", "2331112",
)
START_B = 104
STOP = 106


def encode(value: str) -> dict:
	text = (value or "").strip()
	if not text:
		raise ValueError("Code 128 needs a value")
	if any(ord(char) < 32 or ord(char) > 126 for char in text):
		raise ValueError("Code 128 set B only encodes printable ASCII")
	symbols = [ord(char) - 32 for char in text]
	checksum = START_B
	for position, symbol in enumerate(symbols, start=1):
		checksum += symbol * position
	checksum %= 103
	codes = [START_B, *symbols, checksum, STOP]
	modules = _modules(codes)
	return {
		"symbology": "code128",
		"text": text,
		"modules": modules,
		"svg_thermal": _svg(text, modules, 280, 90),
		"svg_a4": _sheet(text, modules),
	}


def _modules(codes: list[int]) -> str:
	bits = []
	for code in codes:
		black = True
		for width in PATTERNS[code]:
			bits.append(("1" if black else "0") * int(width))
			black = not black
	return "".join(bits)


def _svg(text: str, modules: str, width: int, height: int) -> str:
	bar = width / (len(modules) + 20)
	rects = []
	for index, bit in enumerate(modules):
		if bit != "1":
			continue
		rects.append(
			f'<rect x="{(10 + index) * bar:.2f}" y="8" width="{max(bar, 0.4):.2f}" height="{height - 28}" fill="#1c1915"/>'
		)
	return (
		f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
		f'<rect width="100%" height="100%" fill="#f7f4ee"/>{"".join(rects)}'
		f'<text x="{width / 2}" y="{height - 6}" text-anchor="middle" font-size="12" fill="#1c1915">{text}</text></svg>'
	)


def _sheet(text: str, modules: str) -> str:
	label = _svg(text, modules, 240, 80)
	return (
		'<svg xmlns="http://www.w3.org/2000/svg" width="794" height="1123" viewBox="0 0 794 1123">'
		'<rect width="100%" height="100%" fill="#f7f4ee"/>'
		f'<g transform="translate(40,40)">{label}</g><g transform="translate(420,40)">{label}</g>'
		f'<g transform="translate(40,180)">{label}</g><g transform="translate(420,180)">{label}</g></svg>'
	)
