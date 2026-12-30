#if WINOGRAD
@WINOGRAD@
#else
// One SIMD group consumes eight horizontal feature pixels and produces
// thirty-two display pixels. The tile is complete because 3440 and 1440
// are multiples of 16. Inputs to matrix products are exact signed bytes.
#endif
inline simdgroup_half8x8 asMatrix(half2 pair) {
    simdgroup_half8x8 m;
    m.thread_elements()[0]=pair.x;
    m.thread_elements()[1]=pair.y;
    return m;
}
inline float2 takePair(simdgroup_float8x8 m) {
    return float2(m.thread_elements()[0],m.thread_elements()[1]);
}
inline half2 quantize(float2 x, float lo) {
    return half2(clamp(rint(x),float2(lo),float2(127.f)));
}

@KERNEL@
{
    @EXPOSURE@
    const uint row=(lane>>4)*4+((lane>>1)&3);
    const uint pair=(lane&1)+((lane>>2)&2);
#if WINOGRAD
    const uint x=gl_WorkGroupID.x*8+(row&3)*2, y=gl_WorkGroupID.y*8+simd*4+(row>>2)*2;
    const device char2 *input=reinterpret_cast<const device char2*>(ScratchBuffer._m0);
    auto quad=winograd16<15376,true,true>(input+66547328/2+y*15376+x*8+pair,convW,x,y,lane,
        uint2(MLSR_Optimized_Constants.width,MLSR_Optimized_Constants.height)/2u);
    threadgroup float tile[2*256];
    #pragma clang loop unroll(disable)
    for (uint child=0;child<4;++child) {
#else
    const uint x=gl_WorkGroupID.x*8+row, y=gl_WorkGroupID.y*8+simd;
    const device char2 *input=reinterpret_cast<const device char2*>(ScratchBuffer._m0);
    simdgroup_float8x8 c[2]={simdgroup_float8x8(0.f),simdgroup_float8x8(0.f)};
    half2 center[2];
    #pragma clang loop unroll(full)
    for(uint t=0;t<9;t++) {
        uint u=x+t%3, v=y+t/3;
        uint base=66547328/2 + v*(30752/2)+u*8+pair;
        bool valid=(u-1u<1720u && v-1u<720u);
        #pragma clang loop unroll(full)
        for(uint k=0;k<2;k++) {
            half2 a=valid ? half2(input[base+4*k]) : half2(0);
            if(t==4) center[k]=a;
            auto matrix=asMatrix(a);
            #pragma clang loop unroll(full)
            for(uint j=0;j<2;j++) {
                auto w=asMatrix(convW[(t*4+k*2+j)*32+lane]);
                simdgroup_multiply_accumulate(c[j],matrix,w,c[j]);
            }
        }
    }
#endif
    simdgroup_float8x8 e[4];
    #pragma clang loop unroll(full)
    for(uint j=0;j<4;j++) e[j]=simdgroup_float8x8(0.f);
    #pragma clang loop unroll(full)
    for(uint k=0;k<2;k++) {
#if WINOGRAD
        auto a=asMatrix(quantize((quad.spatial[child][k]+convB[k*4+pair])*convScale,-128.f));
#else
        auto a=asMatrix(quantize((takePair(c[k])+convB[k*4+pair])*convScale,-128.f));
#endif
        #pragma clang loop unroll(full)
        for(uint j=0;j<4;j++)
            simdgroup_multiply_accumulate(e[j],a,asMatrix(expandW[(k*4+j)*32+lane]),e[j]);
    }
    simdgroup_float8x8 p[2]={simdgroup_float8x8(0.f),simdgroup_float8x8(0.f)};
    #pragma clang loop unroll(full)
    for(uint k=0;k<4;k++) {
        auto a=asMatrix(quantize((takePair(e[k])+expandB[k*4+pair])*(1.f/256.f),0.f));
        #pragma clang loop unroll(full)
        for(uint j=0;j<2;j++)
            simdgroup_multiply_accumulate(p[j],a,asMatrix(projectW[(k*2+j)*32+lane]),p[j]);
    }
    simdgroup_float8x8 h[4];
    #pragma clang loop unroll(full)
    for(uint j=0;j<4;j++) h[j]=simdgroup_float8x8(0.f);
    #pragma clang loop unroll(full)
    for(uint k=0;k<2;k++) {
#if WINOGRAD
        float2 r=float2(quad.center[child][k])*.5f+(takePair(p[k])+projectB[k*4+pair])*projectScale;
#else
        float2 r=float2(center[k])*.5f+(takePair(p[k])+projectB[k*4+pair])*projectScale;
#endif
        auto a=asMatrix(quantize(r,-128.f));
        #pragma clang loop unroll(full)
        for(uint j=0;j<4;j++)
            simdgroup_multiply_accumulate(h[j],a,asMatrix(headW[(k*4+j)*32+lane]),h[j]);
    }
#if WINOGRAD
    // Each SIMD group reuses its own tile after all lanes read the previous child.
    simdgroup_barrier(mem_flags::mem_threadgroup);
#else
    threadgroup float tile[8*256];
#endif
    threadgroup float *out=tile+simd*256;
    #pragma clang loop unroll(full)
    for(uint j=0;j<4;j++) simdgroup_store(h[j],out+j*8,32);
    simdgroup_barrier(mem_flags::mem_threadgroup);
    const uint sub=lane&3;
#if WINOGRAD
    uint2 pos=uint2((gl_WorkGroupID.x*8+((lane>>2)&3)*2+(child&1))*2+(sub&1),
                    (gl_WorkGroupID.y*8+simd*4+(lane>>4)*2+(child>>1))*2+(sub>>1));
#else
    uint2 pos=uint2((gl_WorkGroupID.x*8+(lane>>2))*2+(sub&1),y*2+(sub>>1));
#endif
#if WINOGRAD
    // Keep every lane participating in the matrix and barrier above.
    if (pos.x < MLSR_Optimized_Constants.width && pos.y < MLSR_Optimized_Constants.height) {
#endif
    threadgroup float4 *data=reinterpret_cast<threadgroup float4*>(out+lane*8);
    float4 prediction=data[0]+float4(headB[0],headB[1]);
    float4 recurrent=data[1]+float4(headB[2],headB[3]);
    rw_recurrent_0.write(float4(1.0)/(float4(1.0)+exp(-(recurrent*0.0009765625))),pos);
    @GAIN@
    float3 historyColor,result;
    @FILTER@
    rw_history_color.write(historyColor.xyzz,pos);
    rw_mlsr_output_color.write(result.xyzz,pos);
#if WINOGRAD
    }
    }
#endif
}
