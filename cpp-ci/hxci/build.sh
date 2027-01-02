#!/usr/bin/env bash
# Configure, build and test one matrix leg; logs go to $HXCI_LOGS, the build dir is exported to $GITHUB_ENV
# Usage: build.sh all | test-shard <n> <total>
set -euo pipefail

: "${HXCI_SYSTEM:?}" "${HXCI_VARIANT:=Release}" "${HXCI_LEG:?}" "${HXCI_SRC:=.}"
root="$PWD"
logs="${HXCI_LOGS:-$root/.hxci/logs}"
artifacts="$root/.hxci/artifacts"
jobs="${CMAKE_BUILD_PARALLEL_LEVEL:-$(nproc 2>/dev/null || sysctl -n hw.ncpu)}"
mkdir -p "$logs" "$artifacts"
if [ "${HEADLESS:-offscreen}" = offscreen ]; then
    export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-offscreen}"
fi

has_preset() {
    [ -f CMakePresets.json ] &&
        jq -e --arg k "$1" --arg n "$HXCI_VARIANT" '.[$k] // [] | any(.name == $n)' CMakePresets.json >/dev/null
}

configure_and_build() {
    local lower bdir
    lower=$(tr '[:upper:]' '[:lower:]' <<<"$HXCI_VARIANT")
    bdir="$PWD/build/hxci-$HXCI_LEG"
    case "$HXCI_SYSTEM" in
    cmake)
        if [ "${PRESET_MODE:-false}" = true ]; then
            # shellcheck disable=SC2086
            cmake --preset "$HXCI_VARIANT" ${CMAKE_ARGS:-} 2>&1 | tee "$logs/configure.log"
            bdir=$(sed -n 's/^-- Build files have been written to: //p' "$logs/configure.log" | tail -n1)
        else
            # shellcheck disable=SC2086
            cmake -S . -B "$bdir" -G Ninja -DCMAKE_BUILD_TYPE="$HXCI_VARIANT" ${CMAKE_ARGS:-} 2>&1 |
                tee "$logs/configure.log"
        fi
        if has_preset buildPresets; then
            cmake --build --preset "$HXCI_VARIANT" 2>&1 | tee "$logs/build.log"
        else
            cmake --build "$bdir" 2>&1 | tee "$logs/build.log"
        fi
        ;;
    meson)
        case "$lower" in relwithdebinfo) lower=debugoptimized ;; minsizerel) lower=minsize ;; esac
        meson setup "$bdir" --buildtype="$lower" 2>&1 | tee "$logs/configure.log"
        meson compile -C "$bdir" 2>&1 | tee "$logs/build.log"
        ;;
    xmake)
        bdir="$PWD/build"
        xmake f -y -m "$lower" --ccache="$([ "${HXCI_CACHE:-}" = ccache ] && echo y || echo n)" 2>&1 |
            tee "$logs/configure.log"
        xmake -y -j "$jobs" 2>&1 | tee "$logs/build.log"
        ;;
    *)
        echo "::error::不认识的构建系统 $HXCI_SYSTEM"
        exit 2
        ;;
    esac
    BUILD_DIR="$bdir"
    if [ -n "${GITHUB_ENV:-}" ]; then
        printf 'HXCI_BUILD_DIR=%s\nHXCI_ARTIFACTS_DIR=%s\n' "$bdir" "$artifacts" >>"$GITHUB_ENV"
    fi
}

run_tests() {
    local -a select=("$@") wrap=()
    if [ "${HEADLESS:-}" = xvfb ] && command -v xvfb-run >/dev/null; then
        wrap=(xvfb-run -a -s "-screen 0 1600x1000x24")
    fi
    case "$HXCI_SYSTEM" in
    cmake)
        local -a where=(--test-dir "$BUILD_DIR")
        if [ ${#select[@]} -eq 0 ] && has_preset testPresets; then where=(--preset "$HXCI_VARIANT"); fi
        # shellcheck disable=SC2086
        ${wrap[@]+"${wrap[@]}"} ctest "${where[@]}" ${select[@]+"${select[@]}"} --output-on-failure --parallel "$jobs" \
            --output-junit "$logs/junit.xml" ${CTEST_ARGS:-} 2>&1 | tee "$logs/test.log"
        ;;
    meson)
        ${wrap[@]+"${wrap[@]}"} meson test -C "$BUILD_DIR" --num-processes "$jobs" 2>&1 | tee "$logs/test.log"
        cp "$BUILD_DIR/meson-logs/testlog.junit.xml" "$logs/junit.xml" 2>/dev/null || true
        ;;
    xmake) ${wrap[@]+"${wrap[@]}"} xmake test 2>&1 | tee "$logs/test.log" ;;
    esac
}

cd "$HXCI_SRC"
case "${1:-all}" in
all)
    configure_and_build
    if [ "${SHARDS:-1}" -le 1 ]; then run_tests; fi
    ;;
test-shard)
    BUILD_DIR="${HXCI_BUILD_DIR:?}"
    run_tests -I "$2,,$3"
    ;;
*)
    echo "usage: build.sh all | test-shard <n> <total>" >&2
    exit 2
    ;;
esac
