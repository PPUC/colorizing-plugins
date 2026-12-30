#!/usr/bin/env bash
# Builds a plugin as the store does and puts its folder into <out>/<id>.
#
# Usage: build_plugin.sh <plugin sources> <editor sources> <vpinball sources> <id> <out>
#
# The plugin's own build makes the folder: either <build>/<id> with plugin.cfg and the library,
# or "cmake --install" does, as <prefix>/<id>. Its tests run where it has some (ctest).
set -euo pipefail
plugin=$1 editor=$2 vpinball=$3 id=$4 out=$5
build="$out/../build-$id"
options=(-DCMAKE_BUILD_TYPE=Release
         "-DCOLORIZINGDMD_DIR=$editor" "-DVPINBALL_DIR=$vpinball")
case "$(uname -s)" in
    # The libraries GCC brings go into the DLL, so that it needs nothing beside it.
    MINGW*|MSYS*|UCRT*) options+=(-DCMAKE_MODULE_LINKER_FLAGS=-static
                                  -DCMAKE_SHARED_LINKER_FLAGS=-static
                                  -DCMAKE_EXE_LINKER_FLAGS=-static) ;;
    # As the editor's macOS package.
    Darwin) options+=(-DCMAKE_OSX_DEPLOYMENT_TARGET=13.3) ;;
esac
mkdir -p "$out"
cmake -S "$plugin" -B "$build" -G Ninja "${options[@]}"
cmake --build "$build" --parallel 4
ctest --test-dir "$build" --output-on-failure --no-tests=ignore
if [ -f "$build/$id/plugin.cfg" ]; then
    cp -R "$build/$id" "$out/$id"
else
    cmake --install "$build" --prefix "$out/../stage-$id"
    cp -R "$out/../stage-$id/$id" "$out/$id"
fi
# The license goes with every copy.
for name in LICENSE LICENSE.txt LICENSE.md COPYING; do
    if [ -f "$plugin/$name" ] && [ ! -f "$out/$id/$name" ]; then
        cp "$plugin/$name" "$out/$id/"
    fi
done
if [ "$(uname -s)" = Darwin ]; then
    # Without a signature an arm64 library does not load; ad-hoc is enough, as for the editor.
    find "$out/$id" -name '*.dylib' -exec codesign --force --sign - {} \;
fi
find "$out/$id" -type f
