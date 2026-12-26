#include <metal_stdlib>
using namespace metal;

// PSOs 169/171/173/175 clear one padded border in four 16-byte planes.
// Dimensions and byte offsets are specific to the pinned 4K provider shaders.
kernel void fg401_pass@ID@_native(
    device uint4 *scratch [[buffer(0)]],
    device const uint4 *constants [[buffer(2)]],
    uint i [[thread_position_in_grid]])
{
    const uint2 shape = constants[@SLOT@].xy;
    const uint right = min(257u - shape.x, 33u);
    const uint bottom = min(136u - shape.y, 1u);
    const uint row = shape.x + 1u + right;
    const uint leftEnd = row + shape.y;
    const uint rightEnd = leftEnd + shape.y * right;
    if (i >= rightEnd + row * bottom) return;
    uint2 xy;
    if (i < row) {
        xy = uint2(i, 0);
    } else if (i < leftEnd) {
        xy = uint2(0, i - row + 1u);
    } else if (i < rightEnd) {
        uint at = i - leftEnd;
        xy = uint2(shape.x + 1u + at % right, 1u + at / right);
    } else {
        uint at = i - rightEnd;
        xy = uint2(at % row, shape.y + 1u + at / row);
    }
    const uint offset = @BASE@u / 16u + xy.y * 258u + xy.x;
    for (uint plane = 0; plane < 4; ++plane)
        scratch[offset + plane * (565536u / 16u)] = uint4(0);
}
