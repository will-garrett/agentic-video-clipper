PYTHON ?= python3
PIP ?= $(PYTHON) -m pip
FIXTURES ?= fixtures
VIDEO ?= $(FIXTURES)/sample_2min.mp4
SRT ?= $(FIXTURES)/sample_2min.srt
OUT ?= output/demo_highlight.mp4
BRIEF ?= cut a 45-second vertical highlight with a punchy voiced intro and burned-in captions

.PHONY: help install fixture clip verify demo test clean doctor

help:
	@echo "Targets:"
	@echo "  make install   - install Python package (editable) + pytest"
	@echo "  make fixture   - generate 2-minute sample MP4 + SRT"
	@echo "  make clip      - run offline clip pipeline on the fixture"
	@echo "  make verify    - ffprobe-validate $(OUT)"
	@echo "  make demo      - fixture + clip + verify + pytest (single command)"
	@echo "  make test      - run pytest"
	@echo "  make doctor    - check local toolchain"
	@echo "  make clean     - remove fixtures/output/work dirs"

install:
	$(PIP) install -e ".[dev]"

doctor:
	@command -v ffmpeg >/dev/null && ffmpeg -version | head -1 || (echo "missing ffmpeg" && exit 1)
	@command -v ffprobe >/dev/null && ffprobe -version | head -1 || (echo "missing ffprobe" && exit 1)
	@command -v $(PYTHON) >/dev/null && $(PYTHON) --version
	@command -v espeak-ng >/dev/null && espeak-ng --version | head -1 || echo "espeak-ng optional (TTS fallback)"
	@command -v ollama >/dev/null && ollama --version || echo "ollama optional (heuristic scorer used)"
	@command -v ovs >/dev/null && ovs doctor || echo "ovs optional (direct ffmpeg used)"
	@echo "FFMPEG_SKILL_ROOT=$${FFMPEG_SKILL_ROOT:-unset}"

fixture:
	bash scripts/make_sample_fixture.sh $(FIXTURES)

clip: $(VIDEO) $(SRT)
	mkdir -p $(dir $(OUT))
	$(PYTHON) cli.py clip \
		--video $(VIDEO) \
		--transcript $(SRT) \
		--brief "$(BRIEF)" \
		--out $(OUT) \
		--force-heuristic \
		--force-tts-fallback \
		--work-dir $(dir $(OUT)).avc-work

verify:
	$(PYTHON) cli.py verify --video $(OUT) --min-duration 20 --max-duration 90

test:
	$(PYTHON) -m pytest -q

demo: install doctor fixture
	$(MAKE) clip
	$(MAKE) verify
	$(MAKE) test
	@echo ""
	@echo "=== DEMO OK ==="
	@ffprobe -v error -select_streams v:0 -show_entries stream=width,height,codec_name -of default=nw=1 $(OUT)
	@ffprobe -v error -select_streams a:0 -show_entries stream=codec_name -of default=nw=1 $(OUT)
	@ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 $(OUT)

clean:
	rm -rf $(FIXTURES) output .avc-work dist build *.egg-info .pytest_cache
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
