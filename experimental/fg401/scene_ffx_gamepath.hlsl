// Fixed camera with the same reverse-Z projection as both SDK descriptors.
// 0.1 near, 100 far and a vertical focal length of 1.8 in NDC units.
cbuffer Settings : register(b0) {
 float angle, aspect, hud, previousAngle;
 float2 jitter, renderSize;
 float objectX, previousObjectX, cameraX, previousCameraX, cameraZ, previousCameraZ;
};
struct Vertex { float3 p:POSITION; float3 color:COLOR; };
struct Pixel {
 float4 p:SV_Position;
 float3 color:COLOR;
 float4 current:TEXCOORD0;
 float4 previous:TEXCOORD1;
};
float4 project(float3 p,float a) {
 float s=sin(a), c=cos(a);
 float x=p.x*c+p.z*s, z=p.z*c-p.x*s+4.0;
 return float4(x*1.8/aspect,p.y*1.8,0.1*(100.-z)/99.9,z);
}
Pixel VS(Vertex v) {
 Pixel o;
 o.color=v.color;
 o.current=project(v.p,angle);
 o.previous=project(v.p,previousAngle);
 o.p=o.current;
 o.p.xy+=float2(2,-2)*jitter/renderSize*o.p.w;
 if(hud>.5)o.p=float4(v.p,1);
 return o;
}
struct Targets {float4 color:SV_Target0;float2 motion:SV_Target1;};
Targets PS(Pixel p) {
 Targets o;
 o.color=float4(p.color,1);
 o.motion=(p.previous.xy/p.previous.w-p.current.xy/p.current.w)*float2(.5,-.5);
 return o;
}
float4 ColorPS(Pixel p):SV_Target {return float4(p.color,1);}
float4 HudPS(Pixel p):SV_Target {return float4(p.color,1);}
Texture2D<float4> upscaled:register(t0);
float4 FullVS(uint id:SV_VertexID):SV_Position {
 return float4(id==2?3.:-1.,id==1?3.:-1.,0,1);
}
float4 FullPS(float4 p:SV_Position):SV_Target {
 return float4(upscaled.Load(int3(int2(p.xy),0)).rgb,1);
}
float4 FullPSOffset(float4 p:SV_Position):SV_Target {
 return saturate(FullPS(p)+float4(2./255.,2./255.,2./255.,0));
}
