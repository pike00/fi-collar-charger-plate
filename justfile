# Fi collar charger plate — build / render recipes
# OpenSCAD 2021.01 on PATH. Override the binary with OPENSCAD=/path/to/AppImage.

openscad := env_var_or_default("OPENSCAD", "openscad")
# BOSL2 lives in the shared user library dir; export it so `include` resolves.
oscadpath := env_var_or_default("OPENSCADPATH", "/home/will/.local/share/OpenSCAD/libraries")
# Headless host (no X display): xvfb-run gives OpenSCAD a GL context for PNGs.
render   := env_var_or_default("RENDER", "xvfb-run -a " + openscad)
src      := "src/fi-collar-charger-plate.scad"
fn       := "96"

default:
    @just --list

# Check the current SolidCraft model and snapshot; see VERSIONING.md.
model-check:
    python3 bin/model-version.py check

# Refresh the diffable design snapshot after validating the build.
model-snapshot:
    python3 bin/model-version.py snapshot

# Install the project commit hook while preserving existing configured hooks.
install-model-hook:
    python3 bin/model-version.py install-hooks

# Exercise staged-content and hook preservation behavior in isolated repos.
test-model-version:
    python3 -m unittest discover -s tests -p test_model_version.py

# Export the print-ready plate at high $fn.
build:
    OPENSCADPATH={{oscadpath}} {{openscad}} -D '$fn={{fn}}' \
        -o export/fi-collar-charger-plate.stl {{src}}

build-all: build

# Re-render ALL committed PNGs: 5 views + 2 inspection cross-sections.
persp := "--imgsize=1500,1100 --colorscheme=Tomorrow --projection=perspective --viewall --autocenter --render"
ortho := "--imgsize=1500,1000 --colorscheme=Tomorrow --projection=ortho --viewall --autocenter --render"
preview:
    OPENSCADPATH={{oscadpath}} {{render}} -D '$fn={{fn}}' {{persp}} --camera=150,-300,300,0,6,10    -o images/plate-hero.png    {{src}}
    OPENSCADPATH={{oscadpath}} {{render}} -D '$fn={{fn}}' {{persp}} --camera=0,-25,430,0,-6,14      -o images/plate-front.png   {{src}}
    OPENSCADPATH={{oscadpath}} {{render}} -D '$fn={{fn}}' {{persp}} --camera=430,-30,90,0,-6,20     -o images/plate-side.png    {{src}}
    OPENSCADPATH={{oscadpath}} {{render}} -D '$fn={{fn}}' {{persp}} --camera=20,150,210,0,0,8       -o images/plate-topdown.png {{src}}
    OPENSCADPATH={{oscadpath}} {{render}} -D '$fn={{fn}}' --imgsize=1500,1100 --colorscheme=Tomorrow --projection=perspective --render --camera=-58,-150,150,-58,-2,10 -o images/zoom-cup.png {{src}}
    OPENSCADPATH={{oscadpath}} {{render}} -D '$fn={{fn}}' -D 'section=1' {{ortho}} --camera=400,0,40,-58,0,30   -o images/section-cup.png    {{src}}
    OPENSCADPATH={{oscadpath}} {{render}} -D '$fn={{fn}}' -D 'section=2' {{ortho}} --camera=0,-400,40,0,-32,20  -o images/section-cavity.png {{src}}

# Print the derived dimensions (plate size, cup bore, lift) without exporting.
dims:
    OPENSCADPATH={{oscadpath}} {{openscad}} -o /tmp/fi-dims.csg {{src}} 2>&1 | grep ECHO; rm -f /tmp/fi-dims.csg

# SolidCraft studio render: render-hero.png + render-front.png
render *ARGS:
    ../bin/render-solidcraft.py . {{ARGS}}

# Remove generated meshes (PNGs are committed).
clean:
    rm -f export/*.stl
