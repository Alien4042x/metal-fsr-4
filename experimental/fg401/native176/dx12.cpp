#include "../dx12_replay.hpp"

const char replayName[] = "DX176";

int wmain(int argc, wchar_t** argv) {
    setbuf(stdout, nullptr);
    need(argc == 2, "usage: dx12.exe lowered-shader.bin (cwd = capture)");
    const Pass passes[] = {{argv[1], L"b1.bin", 926044, 14, 90, true}};
    return replay(passes, "FG401 pass 176 upload", "grid=14,90,1");
}
