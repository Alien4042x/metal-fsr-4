// Optional GPU work in the low-resolution color pass. No timer or FPS cap.
struct CloudVertex {
    float4 position : SV_Position;
    float2 uv : TEXCOORD0;
};
CloudVertex CloudVS(uint id : SV_VertexID) {
    CloudVertex v;
    float2 t=float2((id<<1u)&2u,id&2u);
    v.position=float4(t*float2(2,-2)+float2(-1,1),.0001,1);
    v.uv=(t-.5)*float2(aspect,1)-float2(jx*aspect/RW,-jy/RH);
    return v;
}
float cloudHash(float3 p) {
    p=frac(p*float3(.1031,.103,.0973));
    p+=dot(p,p.yzx+33.33);
    return frac((p.x+p.y)*p.z);
}
float cloudField(float3 p) {
    float3 b=floor(p),u=frac(p);
    u=u*u*(3.-2.*u);
    float2 plane;
    [unroll] for(int k=0;k<2;k++){
        float3 o=b+float3(0,0,k);
        float a=lerp(cloudHash(o),cloudHash(o+float3(1,0,0)),u.x);
        float c=lerp(cloudHash(o+float3(0,1,0)),cloudHash(o+float3(1,1,0)),u.x);
        plane[k]=lerp(a,c,u.y);
    }
    return lerp(plane.x,plane.y,u.z);
}
float4 CloudPS(CloudVertex v) : SV_Target0 {
    float3 dir=normalize(float3(v.uv,1.4));
    float3 sky=lerp(float3(.14,.28,.52),float3(.81,.72,.56),saturate(.6+v.uv.y));
    float transmission=1.;
    float3 light=0.;
    [loop] for(int k=0;k<CLOUD_STEPS;k++){
        float t=(k+.5)/CLOUD_STEPS;
        float3 p=dir*(3.+t*4.)+float3(11,23,17);
        float n=.62*cloudField(p)+.27*cloudField(p*2.03)+.11*cloudField(p*4.11);
        float density=saturate((n-.46)*4.)*saturate(4.*t*(1.-t));
        float opacity=1.-exp2(-density*8./CLOUD_STEPS);
        light+=transmission*opacity*lerp(float3(.96,.88,.79),float3(.22,.25,.32),t);
        transmission*=1.-opacity;
    }
    return float4(light+transmission*sky,1);
}
