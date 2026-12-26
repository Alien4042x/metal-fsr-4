#include <metal_stdlib>
using namespace metal;

// Clear the tensor border in top, left, right, bottom order. All offsets are bytes.
kernel void fg401_pass@ID@_native(
    device uint4 *scratch [[buffer(0)]],
    device const uint4 *constants [[buffer(2)]],
    uint i [[thread_position_in_grid]])
{
    const uint2 shape = constants[@SLOT@].xy;
    const uint right = min(@MAX_X@u - shape.x, 33u);
    const uint bottom = min(@MAX_Y@u - shape.y, 1u);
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
    const uint offset = xy.y * @ROW@u + xy.x * @SIZE@u;
    if (int(offset + @BASE@u) < 0) return;
    @STORES@
}
