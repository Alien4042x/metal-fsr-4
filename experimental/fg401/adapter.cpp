// Test-only AMD extension adapter. Return the actual AMD provider table,
// including its original dispatch function, without a substitute generator.
#include <windows.h>
#include <unknwn.h>
#include <cstdint>
#include <cstdio>
#include <mutex>
namespace {
constexpr GUID ffxId={0xb58d6601,0x7401,0x4234,{0x81,0x80,0x6f,0xeb,0xfc,0x0e,0x48,0x4c}};
constexpr uint64_t frameGeneration=0x20001;
struct Provider {
 uint32_t version, reserved;
 uint64_t effect, id;
 const char* name;
 void* functions[6];
};
static_assert(sizeof(Provider)==80);
struct Options {int flags[4]={0,1,1,0};void* next=nullptr;};
using UpdateFn=HRESULT(WINAPI*)(void*,unsigned,void*);
struct Interface: IUnknown {virtual HRESULT STDMETHODCALLTYPE Update(void*,unsigned)=0;};
class Adapter final: public Interface {
 LONG refs=1;
public:
 HRESULT STDMETHODCALLTYPE QueryInterface(REFIID id,void** out) override {
  if(!out)return E_POINTER;
  *out=nullptr;
  if(!IsEqualGUID(id,IID_IUnknown)&&!IsEqualGUID(id,ffxId))return E_NOINTERFACE;
  *out=static_cast<Interface*>(this);AddRef();return S_OK;
 }
 ULONG STDMETHODCALLTYPE AddRef() override {return InterlockedIncrement(&refs);}
 ULONG STDMETHODCALLTYPE Release() override {
  const LONG left=InterlockedDecrement(&refs);if(!left)delete this;return left;
 }
 HRESULT STDMETHODCALLTYPE Update(void* data,unsigned size) override {
  if(!data||size!=sizeof(Provider))return E_INVALIDARG;
  auto& table=*static_cast<Provider*>(data);
  if(table.version!=2||table.effect!=frameGeneration)return E_NOINTERFACE;
  static auto dll=LoadLibraryExW(L"amdxcffx64.dll",nullptr,
                                 LOAD_LIBRARY_SEARCH_APPLICATION_DIR|LOAD_LIBRARY_SEARCH_SYSTEM32);
  if(!dll)return E_NOINTERFACE;
  static auto update=reinterpret_cast<UpdateFn>(GetProcAddress(dll,"UpdateFfxApiProviderEx"));
  if(!update)return E_NOINTERFACE;
  static std::once_flag once;
  static HRESULT ready=E_FAIL;
  Options options;
  std::call_once(once,[&](){
   Provider request{2,0,frameGeneration,0,nullptr,{}};
   ready=update(&request,sizeof(request),&options);
   fprintf(stderr,"FG401_INIT hr=%08lx\n",(unsigned long)ready);
  });
  if(ready!=S_OK)return E_NOINTERFACE;
  Provider candidate=table;
  candidate.reserved=0;
  auto result=update(&candidate,sizeof(candidate),&options);
  if(result!=S_OK||candidate.id!=0xf600000081000001ull||!candidate.functions[5]){
   fprintf(stderr,"FG401_UPDATE_FAIL hr=%08lx id=%llx\n",(unsigned long)result,(unsigned long long)candidate.id);
   return E_NOINTERFACE;
  }
  table=candidate;
  return S_OK;
 }
};
}
extern "C" __declspec(dllexport) HRESULT __cdecl AmdExtD3DCreateInterface(IUnknown*,REFIID id,void** out){
 if(!out)return E_POINTER;
 *out=nullptr;if(!IsEqualGUID(id,ffxId))return E_NOINTERFACE;
 *out=static_cast<Interface*>(new Adapter);return S_OK;
}
