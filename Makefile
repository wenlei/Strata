TOOLS := DEVDOCS/tools
PY ?= python
PYRUN = $(PY) -X utf8
.PHONY: dash tracks view gaps hook

dash:   ; @$(PYRUN) $(TOOLS)/gen_dashboard.py DEVDOCS -o DEVDOCS/index.html && echo "DEVDOCS/index.html"
tracks: ; @$(PYRUN) $(TOOLS)/gen_gitgraph.py DEVDOCS/tracks.json -o DEVDOCS/tracks.html && echo "DEVDOCS/tracks.html"
view:   ; @$(PYRUN) $(TOOLS)/serve_gitgraph.py DEVDOCS/tracks.json --port 8800
gaps:   ; @$(PYRUN) $(TOOLS)/gaps.py .
hook:   ; @$(PYRUN) $(TOOLS)/install_hook.py .
