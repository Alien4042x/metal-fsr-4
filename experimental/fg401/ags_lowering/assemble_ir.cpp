#include <windows.h>
#include <d3dcompiler.h>
#include <cstdio>
#include <vector>
#include <cstring>
// ABI declarations from Microsoft's dxcapi.h. IDxcBlob shares ID3DBlob's methods.
struct Operation : IUnknown {
 virtual HRESULT STDMETHODCALLTYPE GetStatus(HRESULT*)=0;
 virtual HRESULT STDMETHODCALLTYPE GetResult(ID3DBlob**)=0;
 virtual HRESULT STDMETHODCALLTYPE GetErrorBuffer(ID3DBlob**)=0;
};
struct Optimizer : IUnknown {
 virtual HRESULT STDMETHODCALLTYPE GetAvailablePassCount(UINT32*)=0;
 virtual HRESULT STDMETHODCALLTYPE GetAvailablePass(UINT32,IUnknown**)=0;
 virtual HRESULT STDMETHODCALLTYPE RunOptimizer(ID3DBlob*,LPCWSTR*,UINT32,ID3DBlob**,ID3DBlob**)=0;
};
struct Validator : IUnknown {
 virtual HRESULT STDMETHODCALLTYPE Validate(ID3DBlob*,UINT32,Operation**)=0;
};
struct Assembler : IUnknown {
 virtual HRESULT STDMETHODCALLTYPE AssembleToContainer(ID3DBlob*,Operation**)=0;
};
static bool write(const char* path, ID3DBlob* blob){
 FILE* f=fopen(path,"wb");if(!f)return false;
 bool ok=fwrite(blob->GetBufferPointer(),1,blob->GetBufferSize(),f)==blob->GetBufferSize();return fclose(f)==0&&ok;
}
int main(int argc,char**argv){
 if(argc!=5)return 1; // explicit dxcompiler path, input LL, output container, output LL
 auto dll=LoadLibraryA(argv[1]);if(!dll){printf("LOAD_FAIL %lu\n",GetLastError());return 2;}
 using Create=HRESULT(WINAPI*)(REFCLSID,REFIID,void**);
 auto create=reinterpret_cast<Create>(GetProcAddress(dll,"DxcCreateInstance"));if(!create)return 3;
 const GUID cls={0xd728db68,0xf903,0x4f80,{0x94,0xcd,0xdc,0xcf,0x76,0xec,0x71,0x51}};
 const GUID iid={0x091f7a26,0x1c1f,0x4948,{0x90,0x4b,0xe6,0xe3,0xa8,0xa7,0x71,0xd5}};
 Assembler* assembler=nullptr;HRESULT hr=create(cls,iid,reinterpret_cast<void**>(&assembler));
 printf("ASSEMBLER_CREATE hr=%08lx\n",(unsigned long)hr);if(FAILED(hr))return 4;
 FILE*f=fopen(argv[2],"rb");if(!f)return 5;fseek(f,0,SEEK_END);long size=ftell(f);rewind(f);
 if(size<=0||size>32*1024*1024){fclose(f);return 6;}
 ID3DBlob*input=nullptr;if(FAILED(D3DCreateBlob(size,&input))){fclose(f);return 7;}
 auto n=fread(input->GetBufferPointer(),1,size,f);fclose(f);if(n!=static_cast<size_t>(size))return 8;
 if(GetEnvironmentVariableA("WMMA_OPTIMIZE_IR",nullptr,0)){
  const GUID oc={0xae2cd79f,0xcc22,0x453f,{0x9b,0x6b,0xb1,0x24,0xe7,0xa5,0x20,0x4c}};
  const GUID oi={0x25740e2e,0x9cba,0x401b,{0x91,0x19,0x4f,0xb4,0x2f,0x39,0xf2,0x70}};
  Optimizer*opt=nullptr;hr=create(oc,oi,reinterpret_cast<void**>(&opt));if(FAILED(hr))return 20;
  LPCWSTR options[]={L"-opt-fn-passes",L"-instcombine",L"-simplifycfg",L"-dce",L"-early-cse",L"-opt-mod-passes"};
  ID3DBlob *optimized=nullptr,*messages=nullptr;hr=opt->RunOptimizer(input,options,6,&optimized,&messages);opt->Release();
  if(messages){printf("%.*s",int(messages->GetBufferSize()),(const char*)messages->GetBufferPointer());messages->Release();}
  printf("OPTIMIZE hr=%08lx\n",(unsigned long)hr);if(FAILED(hr)||!optimized)return 21;
  input->Release();input=optimized;
 }
 ID3DBlob*output=nullptr;
 if(input->GetBufferSize()>=4 && !memcmp(input->GetBufferPointer(),"DXBC",4)){output=input;assembler->Release();}
 else {
 Operation*op=nullptr;hr=assembler->AssembleToContainer(input,&op);input->Release();assembler->Release();
 printf("ASSEMBLE_CALL hr=%08lx\n",(unsigned long)hr);if(FAILED(hr)||!op)return 9;
 HRESULT status=E_FAIL;hr=op->GetStatus(&status);printf("ASSEMBLE_STATUS hr=%08lx status=%08lx\n",(unsigned long)hr,(unsigned long)status);
 ID3DBlob*errors=nullptr;op->GetErrorBuffer(&errors);if(errors){printf("%.*s",int(errors->GetBufferSize()),(const char*)errors->GetBufferPointer());errors->Release();}
 if(FAILED(hr)||FAILED(status)){op->Release();return 10;}
 hr=op->GetResult(&output);op->Release();if(FAILED(hr)||!output)return 11;
 }
 const GUID validator_cls={0x8ca3e215,0xf728,0x4cf3,{0x8c,0xdd,0x88,0xaf,0x91,0x75,0x87,0xa1}};
 const GUID validator_iid={0xa6e82bd2,0x1fd7,0x4826,{0x98,0x11,0x28,0x57,0xe7,0x97,0xf4,0x9a}};
 Validator*validator=nullptr;
 if(!GetEnvironmentVariableA("WMMA_SKIP_VALIDATE",nullptr,0)){
 hr=create(validator_cls,validator_iid,reinterpret_cast<void**>(&validator));
 printf("VALIDATOR_CREATE hr=%08lx\n",(unsigned long)hr);if(FAILED(hr))return 16;
 Operation*validation=nullptr;hr=validator->Validate(output,1,&validation);validator->Release();
 printf("VALIDATE_CALL hr=%08lx\n",(unsigned long)hr);if(FAILED(hr)||!validation)return 17;
 HRESULT valid=E_FAIL;validation->GetStatus(&valid);ID3DBlob*diagnostic=nullptr;validation->GetErrorBuffer(&diagnostic);
 if(diagnostic){printf("%.*s",int(diagnostic->GetBufferSize()),(const char*)diagnostic->GetBufferPointer());diagnostic->Release();}
 validation->Release();printf("VALIDATE_STATUS=%08lx\n",(unsigned long)valid);if(FAILED(valid))return 18;
 }
 if(!write(argv[3],output))return 12;
 const GUID compiler_cls={0x73e22d93,0xe6ce,0x47f3,{0xb5,0xbf,0xf0,0x66,0x4f,0x39,0xc1,0xb0}};
 const GUID compiler_iid={0x8c210bf3,0x011f,0x4422,{0x8d,0x70,0x6f,0x9a,0xcb,0x8d,0xb6,0x17}};
 IUnknown*compiler=nullptr;if(FAILED(create(compiler_cls,compiler_iid,reinterpret_cast<void**>(&compiler))))return 13;
 using Disassemble=HRESULT(STDMETHODCALLTYPE*)(IUnknown*,ID3DBlob*,ID3DBlob**);
 auto dis=reinterpret_cast<Disassemble>((*reinterpret_cast<void***>(compiler))[5]);ID3DBlob*text=nullptr;
 hr=dis(compiler,output,&text);printf("REDISASSEMBLE hr=%08lx bytes=%llu\n",(unsigned long)hr,(unsigned long long)output->GetBufferSize());output->Release();compiler->Release();
 if(FAILED(hr)||!text)return 14;bool ok=write(argv[4],text);text->Release();return ok?0:15;
}
