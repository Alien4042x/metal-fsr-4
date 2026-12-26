#include <windows.h>
#include <d3dcompiler.h>
#include <cstdio>
#include <string>
int main(int argc,char** argv){if(argc!=2)return 1;auto dll=LoadLibraryW(L"dxcompiler.dll");if(!dll)return 2;
 const GUID clsid={0x73e22d93,0xe6ce,0x47f3,{0xb5,0xbf,0xf0,0x66,0x4f,0x39,0xc1,0xb0}},iid={0x8c210bf3,0x011f,0x4422,{0x8d,0x70,0x6f,0x9a,0xcb,0x8d,0xb6,0x17}};
 using Create=HRESULT(WINAPI*)(REFCLSID,REFIID,void**);auto create=reinterpret_cast<Create>(GetProcAddress(dll,"DxcCreateInstance"));if(!create)return 3;IUnknown* compiler=nullptr;HRESULT hr=create(clsid,iid,reinterpret_cast<void**>(&compiler));if(FAILED(hr))return 4;
 using Disassemble=HRESULT(STDMETHODCALLTYPE*)(IUnknown*,ID3DBlob*,ID3DBlob**);auto dis=reinterpret_cast<Disassemble>((*reinterpret_cast<void***>(compiler))[5]);
 std::string dir=argv[1];WIN32_FIND_DATAA info{};HANDLE h=FindFirstFileA((dir+"\\fg-shader-*.bin").c_str(),&info);if(h==INVALID_HANDLE_VALUE)return 5;unsigned count=0,failed=0;
 do{if(info.nFileSizeHigh||info.nFileSizeLow>8*1024*1024){failed++;continue;}std::string path=dir+"\\"+info.cFileName;FILE* f=fopen(path.c_str(),"rb");if(!f){failed++;continue;}ID3DBlob *input=nullptr,*output=nullptr;if(FAILED(D3DCreateBlob(info.nFileSizeLow,&input))){fclose(f);failed++;continue;}auto n=fread(input->GetBufferPointer(),1,info.nFileSizeLow,f);fclose(f);hr=n==info.nFileSizeLow?dis(compiler,input,&output):E_FAIL;input->Release();if(FAILED(hr)){printf("DISASSEMBLE_FAIL %s hr=%08lx\n",info.cFileName,(unsigned long)hr);failed++;continue;}path+=".ll";f=fopen(path.c_str(),"wb");if(!f){failed++;output->Release();continue;}if(fwrite(output->GetBufferPointer(),1,output->GetBufferSize(),f)!=output->GetBufferSize())failed++;fclose(f);output->Release();count++;
 }while(FindNextFileA(h,&info));FindClose(h);compiler->Release();printf("DISASSEMBLED count=%u failed=%u\n",count,failed);return failed?6:0;}
