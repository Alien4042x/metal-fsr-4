#!/bin/sh
# One entry point for the complete Metal FSR 4 package.
set -eu
project_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
run_choice() {
    case "$1" in
        1|build) action=build ;;
        2|verify) action=verify ;;
        3|status) action=status ;;
        4|exit|quit) exit 0 ;;
        help|--help|-h)
            printf '%s\n' 'Usage: ./build.sh [build|verify|status|exit]' \
                'Without arguments: open the interactive menu. See docs/build.md.'
            return 0 ;;
        *) printf 'Unknown option: %s\n' "$1" >&2; return 2 ;;
    esac
    python3 -B "$project_dir/tools/release.py" "$action"
}

if [ "$#" -gt 1 ]; then
    printf '%s\n' 'Expected one command. See ./build.sh --help.' >&2
    exit 2
fi
if [ "$#" -eq 1 ]; then
    run_choice "$1"
    exit $?
fi
while :; do
    printf '\n%s\n' '1. Build package' '2. Verify package' '3. Show status' '4. Exit'
    printf 'Choose a number or command: '
    if ! IFS= read -r choice; then printf '\n'; exit 0; fi
    run_choice "$choice" || printf 'Command failed (%s).\n' "$?" >&2
done
