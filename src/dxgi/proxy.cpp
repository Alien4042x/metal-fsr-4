// WineForge-Internal: fsr4/dynamic-dxgi-entry-admission-v1.
// Forwards DXGI to the configured backend and wraps supported swapchains for FG.
#include <windows.h>
#include <dxgi1_6.h>
#include <mutex>
#include <cstdio>
#include "game_adapter.hpp"
#include "fg_runtime.hpp"
namespace {
HMODULE backend=nullptr;
std::once_flag once;
FARPROC entry(const char* name) noexcept {
 try {std::call_once(once,[]{
  wchar_t path[32768]{};
  SetLastError(ERROR_SUCCESS);
  DWORD n=GetEnvironmentVariableW(L"METAL_FG_DXGI_BACKEND",path,32768);
  const bool automatic=!n&&GetLastError()==ERROR_ENVVAR_NOT_FOUND;
  const auto backendPath=automatic?wfFgRuntime::d3dmetalDxgiPath():std::wstring(path,n<32768?n:0);
  if(backendPath.size()<3||!((backendPath[1]==L':'&&(backendPath[2]==L'\\'||backendPath[2]==L'/'))||
      (backendPath[0]==L'\\'&&backendPath[1]==L'\\')))return;
  HMODULE self=nullptr;
  if(!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,reinterpret_cast<LPCWSTR>(&entry),&self))return;
  HMODULE loaded=LoadLibraryExW(backendPath.c_str(),nullptr,LOAD_WITH_ALTERED_SEARCH_PATH);
  if(loaded==self){if(loaded)FreeLibrary(loaded);fprintf(stderr,"FG_DXGI_BACKEND rejected=self_recursion\n");return;}
  backend=loaded;
  fprintf(stderr,"FG_DXGI_BACKEND loaded=%u error=%lu\n",unsigned(backend!=nullptr),backend?0ul:GetLastError());
#ifdef WF_FG_PACKED_ASSETS
  wfGameFg::automaticProfileAvailable=loaded&&!wfGameFg::gameOwnsGeneration.load()&&
                                      (!automatic||wfFgRuntime::packedProfileReady(self));
  if(automatic) {
   fprintf(stderr,"FG_DXGI_AUTO profile=%s\n",wfGameFg::automaticProfileAvailable?"packed":"forward");
  }
#endif
 });}catch(...){return nullptr;}
 return backend?GetProcAddress(backend,name):nullptr;
}
}
// 0 = private helper / inactive, 1 = DXGI adapter, 2 = yielded to the game.
extern "C" __declspec(dllexport) unsigned WINAPI WfFgAdapterState(unsigned yield){
 if(yield)wfGameFg::gameOwnsGeneration.store(true);
#ifdef WF_FG_PACKED_ASSETS
 if(!wfGameFg::automaticProfileAvailable.load())return 0;
#endif
 if(wfGameFg::gameOwnsGeneration.load())return 2;
 return wfGameFg::requested()?1:0;
}
extern "C" HRESULT WINAPI wfCreateDXGIFactory(REFIID iid,void** out){
 auto fn=reinterpret_cast<HRESULT(WINAPI*)(REFIID,void**)>(entry("CreateDXGIFactory"));
 if(!fn){if(out)*out=nullptr;return DXGI_ERROR_UNSUPPORTED;}
 const auto hr=fn(iid,out);fprintf(stderr,"FG_DXGI_FACTORY version=0 hr=%08lx\n",(unsigned long)hr);if(SUCCEEDED(hr))wfGameFg::wrapFactory(iid,out);return hr;
}
extern "C" HRESULT WINAPI wfCreateDXGIFactory1(REFIID iid,void** out){
 auto fn=reinterpret_cast<HRESULT(WINAPI*)(REFIID,void**)>(entry("CreateDXGIFactory1"));
 if(!fn){if(out)*out=nullptr;return DXGI_ERROR_UNSUPPORTED;}
 const auto hr=fn(iid,out);fprintf(stderr,"FG_DXGI_FACTORY version=1 hr=%08lx\n",(unsigned long)hr);if(SUCCEEDED(hr))wfGameFg::wrapFactory(iid,out);return hr;
}
extern "C" HRESULT WINAPI wfCreateDXGIFactory2(UINT flags,REFIID iid,void** out){
 auto fn=reinterpret_cast<HRESULT(WINAPI*)(UINT,REFIID,void**)>(entry("CreateDXGIFactory2"));
 if(!fn){if(out)*out=nullptr;return DXGI_ERROR_UNSUPPORTED;}
 const auto hr=fn(flags,iid,out);fprintf(stderr,"FG_DXGI_FACTORY version=2 hr=%08lx\n",(unsigned long)hr);if(SUCCEEDED(hr))wfGameFg::wrapFactory(iid,out);return hr;
}
extern "C" HRESULT WINAPI wfDXGIGetDebugInterface1(UINT flags,REFIID iid,void** out){
 auto fn=reinterpret_cast<HRESULT(WINAPI*)(UINT,REFIID,void**)>(entry("DXGIGetDebugInterface1"));
 if(!fn){if(out)*out=nullptr;return DXGI_ERROR_UNSUPPORTED;}return fn(flags,iid,out);
}
extern "C" HRESULT WINAPI wfDXGIDeclareAdapterRemovalSupport(){
 auto fn=reinterpret_cast<HRESULT(WINAPI*)()>(entry("DXGIDeclareAdapterRemovalSupport"));return fn?fn():DXGI_ERROR_UNSUPPORTED;
}
extern "C" HRESULT WINAPI wfDXGID3D10CreateDevice(HMODULE module,IDXGIFactory* factory,IDXGIAdapter* adapter,UINT flags,const void* levels,UINT count,void** out){
 auto fn=reinterpret_cast<HRESULT(WINAPI*)(HMODULE,IDXGIFactory*,IDXGIAdapter*,UINT,const void*,UINT,void**)>(entry("DXGID3D10CreateDevice"));
 if(!fn){if(out)*out=nullptr;return DXGI_ERROR_UNSUPPORTED;}return fn(module,factory,adapter,flags,levels,count,out);
}
extern "C" HRESULT WINAPI wfDXGID3D10RegisterLayers(const void* layers,UINT count){
 auto fn=reinterpret_cast<HRESULT(WINAPI*)(const void*,UINT)>(entry("DXGID3D10RegisterLayers"));return fn?fn(layers,count):DXGI_ERROR_UNSUPPORTED;
}
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
#include "native_fg_graph.hpp"
extern "C" __declspec(dllexport) BOOL WINAPI WfFgPrepareNativeTranslation(ID3D12Device* device, HMODULE provider) noexcept {
 try {
  if (!device || !provider || !fsrSwitches::nativeFrameGeneration()) return FALSE;
  HMODULE self = nullptr;
  if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                          reinterpret_cast<LPCWSTR>(&WfFgPrepareNativeTranslation), &self)) return FALSE;
  wchar_t path[4096]{};
  const DWORD length = GetModuleFileNameW(self, path, ARRAYSIZE(path));
  if (!length || length >= ARRAYSIZE(path)) return FALSE;
  std::wstring directory(path, length);
  const auto separator = directory.find_last_of(L"\\/");
  if (separator == std::wstring::npos) return FALSE;
  directory.resize(separator + 1);
  if (!directory.compare(0, 5, L"unix\\")) directory.replace(0, 5, L"Z:\\");
  else if (!directory.compare(0, 9, L"\\\\?\\unix\\")) directory.replace(0, 9, L"Z:\\");
  if (directory.size() < 3 || directory[1] != L':' || directory[2] != L'\\') return FALSE;
  const metalFgShaderCache::NativeInstall native{provider, self, directory};
  return metalFgShaderCache::prepare(device, &native);
 } catch (...) {
  return FALSE;
 }
}
extern "C" __declspec(dllexport) BOOL WINAPI WfFgSetNativeTranslationScope(BOOL enabled) noexcept {
 auto prior=metalFgShaderCache::setNativeScope(enabled);
 FgCapture176::inProvider=metalFgShaderCache::nativeScope;
 return prior;
}
#endif
