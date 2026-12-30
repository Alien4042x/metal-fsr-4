"""Run the production loader with host-side Wine, renderer and FG doubles."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]

MOCKS = r"""
#pragma once
#include <cassert>
#include <cstring>
#include <cwchar>
#include <map>
#include <stdexcept>
#include <string>
#define __declspec(x)
#define WINAPI
#define ARRAYSIZE(a) (sizeof(a)/sizeof((a)[0]))
#define _wcsicmp wcscasecmp
#include "upscalers/include/ffx_upscale.h"
using DWORD = unsigned long;
using UINT = unsigned;
using HMODULE = void*;
using LPCWSTR = const wchar_t*;
constexpr DWORD ERROR_SUCCESS=0, ERROR_ENVVAR_NOT_FOUND=203;
constexpr int GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS=1, GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT=2,
    GET_MODULE_HANDLE_EX_FLAG_PIN=4, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR=8, LOAD_LIBRARY_SEARCH_DEFAULT_DIRS=16;
constexpr int TRUE=1, CSTR_EQUAL=2;
std::map<std::wstring,std::wstring> env;
DWORD lastError;
void SetLastError(DWORD error){lastError=error;}
DWORD GetLastError(){return lastError;}
DWORD GetEnvironmentVariableW(LPCWSTR key,wchar_t* out,DWORD size){
    if(!env.count(key)){lastError=ERROR_ENVVAR_NOT_FOUND;return 0;}
    const auto& text=env.at(key);
    if(text.size()>=size)return text.size()+1;
    wcscpy(out,text.c_str());return text.size();
}
const wchar_t* image=L"C:\\Game\\Unlisted.exe";
unsigned owner;
unsigned state(unsigned yield){if(yield)owner=2;return owner;}
int module,game;
DWORD GetModuleFileNameW(HMODULE h,wchar_t* out,DWORD n){
    auto path=h?L"C:\\test\\loader.dll":image;
    if(wcslen(path)>=n)return n;
    wcscpy(out,path);return wcslen(path);
}
std::map<std::wstring,int> ini{{L"Enable",1}};
int GetPrivateProfileIntW(LPCWSTR,LPCWSTR key,int fallback,LPCWSTR){
    return ini.count(key)?ini.at(key):fallback;
}
bool GetModuleHandleExW(int,LPCWSTR,HMODULE* m){*m=&module;return true;}
HMODULE LoadLibraryExW(LPCWSTR,void*,int){return &game;}
HMODULE GetModuleHandleW(LPCWSTR){return &module;}
int CompareStringOrdinal(LPCWSTR,int,LPCWSTR,int,int){return 0;}
int originalCalls, upscaleCalls, prepareCalls, originalPrepareCalls, nativeCalls;
bool failOriginal, cameraAvailable=true;
constexpr UINT flags=FFX_UPSCALE_ENABLE_DEPTH_INVERTED;
ffxReturnCode_t create(ffxContext* c,ffxApiHeader* h,const ffxAllocationCallbacks*){*c=h;return 0;}
ffxReturnCode_t destroy(ffxContext* c,const ffxAllocationCallbacks*){*c=nullptr;return 0;}
ffxReturnCode_t configure(ffxContext*,const ffxApiHeader*){return 0;}
ffxReturnCode_t query(ffxContext*,ffxApiHeader* desc){
    auto* q=reinterpret_cast<ffxQueryDescGetVersions*>(desc);
    *q->outputCount=1;
    if(q->versionIds)q->versionIds[0]=1;
    if(q->versionNames)q->versionNames[0]="3.1.6";
    return 0;
}
ffxReturnCode_t dispatch(ffxContext*,const ffxApiHeader*){++originalCalls;return failOriginal?1:0;}
unsigned prepare(const ffxDispatchDescUpscale*,UINT options){assert(options==flags);++prepareCalls;return cameraAvailable;}
unsigned prepareOriginal(const ffxDispatchDescUpscale* input,UINT options){
    ++originalPrepareCalls;return prepare(input,options);
}
void* GetProcAddress(HMODULE,const char* name){
    if(!strcmp(name,"WfFgAdapterState"))return owner?(void*)state:nullptr;
    if(!strcmp(name,"ffxCreateContext"))return (void*)create;
    if(!strcmp(name,"ffxDestroyContext"))return (void*)destroy;
    if(!strcmp(name,"ffxQuery"))return (void*)query;
    if(!strcmp(name,"ffxDispatch"))return (void*)dispatch;
    if(!strcmp(name,"ffxConfigure"))return (void*)configure;
    if(!strcmp(name,"WfFgPrepareUpscale"))return (void*)prepare;
    if(!strcmp(name,"WfFgPrepareOriginalUpscale"))return (void*)prepareOriginal;
    return nullptr;
}
struct ID3D12Device{}; struct ID3D12GraphicsCommandList{}; struct ID3D12Resource{};
constexpr unsigned FFX_API_CREATE_CONTEXT_DESC_TYPE_BACKEND_DX12=0x2000002;
struct ffxCreateBackendDX12Desc {ffxApiHeader header; ID3D12Device* device;};
struct Fsr4D3D12Context {
    template<class... T> Fsr4D3D12Context(T&&...) {}
    bool dispatch(const ffxDispatchDescUpscale&,std::string&){++upscaleCalls;return true;}
    void invalidateHistory(){}
    uint64_t allocatedBytes(){return 0;}
    template<class... T> bool recordHistoryReadback(T...){return false;}
    template<class... T> bool recordTensorReadback(T...){return false;}
};
constexpr unsigned fg=0x20001;
struct FsrNativeFgUpgrade {
    template<class... T> FsrNativeFgUpgrade(T...) {}
    void created(ffxContext*,ffxApiHeader*,const ffxAllocationCallbacks*){}
    ffxReturnCode_t destroyGame(ffxContext* c,const ffxAllocationCallbacks* a){return destroy(c,a);}
    ffxReturnCode_t queryGame(ffxContext* c,ffxApiHeader* h){return query(c,h);}
    ffxReturnCode_t configureGame(ffxContext* c,const ffxApiHeader* h){return configure(c,h);}
    ffxReturnCode_t dispatchGame(ffxContext* c,const ffxApiHeader* h){
        if(h->type!=fg)return dispatch(c,h);
        ++nativeCalls;return 0;
    }
};
void traceInit(const std::wstring&,bool){} void traceCreate(...){} void traceConfigure(...){}
void traceDispatch(...){} void traceRoute(...){}
"""

TEST = r"""
#include "fsr4_ffx_provider.cpp"
int main(int argc,char** argv){
    assert(argc==4);
    bool up=argv[1][0]=='1', enabled=argv[2][0]=='1', adapter=argv[3][0]=='1';
    owner=adapter;
    env[L"ACTIVE_GRAPHICS_BACKEND"]=L"d3dmetal";
    assert(fsrSwitches::upscaler(L"profile.ini")); // legacy opt-in
    assert(!fsrSwitches::upgrade31(L"profile.ini"));
    env[L"Enabled_Metal_FSR4"]=L"1";
    assert(fsrSwitches::upgrade31(L"profile.ini"));
    ini[L"UpgradeFSR31"]=0;
    assert(!fsrSwitches::upgrade31(L"profile.ini"));
    env[L"METAL_FSR4_UPGRADE31"]=L"1";
    assert(fsrSwitches::upgrade31(L"profile.ini"));
    ini[L"UpgradeFSR31"]=1;
    env[L"METAL_FSR4_UPGRADE31"]=L"0";
    assert(!fsrSwitches::upgrade31(L"profile.ini"));
    ini.erase(L"UpgradeFSR31");env.erase(L"METAL_FSR4_UPGRADE31");
    assert(fsrSwitches::route()==fsrSwitches::FgRoute::original);
    env[L"Enabled_Metal_FSR4"]=up?L"1":L"0";
    env[L"Enabled_Metal_FG"]=enabled?L"1":L"0";
    env[L"GRAPHICS_BACKEND"]=L"dxmt";
    assert(fsrSwitches::route()==fsrSwitches::FgRoute::original);
    env.erase(L"GRAPHICS_BACKEND");
    ID3D12Device device;
    ffxOverrideVersion pinned{{FFX_API_DESC_TYPE_OVERRIDE_VERSION,nullptr},1};
    ffxCreateBackendDX12Desc backend{{FFX_API_CREATE_CONTEXT_DESC_TYPE_BACKEND_DX12,&pinned.header},&device};
    ffxCreateContextDescUpscale settings{};
    settings.header={FFX_API_CREATE_CONTEXT_DESC_TYPE_UPSCALE,&backend.header}; settings.flags=flags;
    ffxContext upscale=nullptr, effect=nullptr;
    ffxApiHeader generation{fg,nullptr};
    assert(ffxCreateContext(&upscale,&settings.header,nullptr)==0);
    ffxDispatchDescUpscale input{};
    input.header.type=FFX_API_DISPATCH_DESC_TYPE_UPSCALE;
    assert(ffxDispatch(&upscale,&input.header)==0);
    assert(upscaleCalls==up && originalCalls==!up && prepareCalls==(adapter&&enabled));
    assert(originalPrepareCalls==(!up&&adapter&&enabled));
    if(!up){
        failOriginal=true;
        assert(ffxDispatch(&upscale,&input.header)!=0);
        assert(prepareCalls==(adapter&&enabled));
        failOriginal=false;
        cameraAvailable=false;
        assert(ffxDispatch(&upscale,&input.header)==0 && prepareCalls==2*(adapter&&enabled));
    }
    // A later game-owned FG context takes precedence over DXGI.
    assert(ffxCreateContext(&effect,&generation,nullptr)==0);
    assert(owner==(adapter&&enabled?2u:unsigned(adapter)));
    const int forwarded=originalCalls;
    assert(ffxDispatch(&effect,&generation)==0);
    assert(nativeCalls==(!adapter&&enabled) && originalCalls==forwarded+int(!nativeCalls));
    if(adapter&&enabled){
        auto calls=prepareCalls;
        assert(ffxDispatch(&upscale,&input.header)==0 && prepareCalls==calls);
        assert(fsrSwitches::route()==fsrSwitches::FgRoute::original);
    }
    assert(ffxDestroyContext(&upscale,nullptr)==0 && ffxDestroyContext(&effect,nullptr)==0);
    assert(contexts.empty());
    const auto prior=prepareCalls;
    settings.header.pNext=nullptr;
    assert(ffxCreateContext(&upscale,&settings.header,nullptr)==0);
    assert(ffxDispatch(&upscale,&input.header)==0 && prepareCalls==prior);
    assert(ffxDestroyContext(&upscale,nullptr)==0 && contexts.empty());
}
"""


class ProviderSwitchTests(unittest.TestCase):
    def test_wine_routes_by_active_renderer_imports(self):
        patch = (ROOT / 'patches/process-dxgi-proxy.patch').read_text()
        code = '\n'.join(line[1:] for line in patch.splitlines() if line.startswith('+'))
        self.assertNotIn('.exe"', code.casefold())
        self.assertIn('!fg_renderer_imports( fg_imports )', code)
        start = code.index('struct fg_dependencies')
        end = code.index('static BOOL fg_dxgi_runtime_ready', start)
        probe = r"""
#include "fsr_switches.hpp"
#define WF_FG_PACKED_ASSETS 1
#include "async_mode.hpp"
#include <algorithm>
#include <initializer_list>
#include <new>
using BOOL=int;
using WCHAR=wchar_t;
using ULONG=unsigned long;
using ULONG_PTR=uintptr_t;
#define min(a,b) std::min<DWORD>(a,b)
#define FALSE 0
#define __TRY try
#define __EXCEPT_PAGE_FAULT catch(...)
#define __ENDTRY
#define _stricmp strcasecmp
#define LDR_WINE_INTERNAL 4
#define LDR_PROCESS_ATTACHED 8
#define get_rva(ptr,rva) ((ptr)+(rva))
struct UNICODE_STRING { size_t Length=0; LPCWSTR Buffer=nullptr; };
bool RtlEqualUnicodeString(const UNICODE_STRING* a,const UNICODE_STRING* b,BOOL ignorecase){
    assert(ignorecase);
    return a->Length==b->Length && !wcsncasecmp(a->Buffer,b->Buffer,a->Length/sizeof(wchar_t));
}
struct WINE_MODREF {
    bool system;
    struct {
        int Flags; char* DllBase; DWORD SizeOfImage;
        UNICODE_STRING FullDllName{},BaseDllName{};
    } ldr;
};
std::map<std::wstring,WINE_MODREF*> loaded;
WINE_MODREF* find_basename_module(LPCWSTR name){
    auto it=loaded.find(name);
    return it==loaded.end()?nullptr:it->second;
}
void locate(WINE_MODREF& module,LPCWSTR file){
    module.ldr.FullDllName={wcslen(file)*sizeof(wchar_t),file};
    auto base=wcsrchr(file,L'\\')+1;
    module.ldr.BaseDllName={wcslen(base)*sizeof(wchar_t),base};
}
#define IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT 13
struct IMAGE_DELAYLOAD_DESCRIPTOR {
    struct { unsigned AllAttributes=0; } Attributes;
    unsigned DllNameRVA=0,ModuleHandleRVA=0,ImportAddressTableRVA=0,ImportNameTableRVA=0;
    unsigned BoundImportAddressTableRVA=0,UnloadInformationTableRVA=0,TimeDateStamp=0;
};
char* delayedImage=nullptr;
ULONG delaySize=2*sizeof(IMAGE_DELAYLOAD_DESCRIPTOR);
IMAGE_DELAYLOAD_DESCRIPTOR* RtlImageDirectoryEntryToData(char* base,BOOL mapped,int entry,ULONG* size){
    assert(mapped && entry==IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT);
    *size=delaySize;
    return base==delayedImage?reinterpret_cast<IMAGE_DELAYLOAD_DESCRIPTOR*>(base+256):nullptr;
}
struct IMAGE_IMPORT_DESCRIPTOR { int Name; };
struct fg_import_scope {
    const fg_import_scope* parent;
    WINE_MODREF* module;
    const IMAGE_IMPORT_DESCRIPTOR* imports;
    int count;
};
""" + code[start:end].replace('deps = {0};','deps = {};') + r"""
struct Imports {
    alignas(IMAGE_DELAYLOAD_DESCRIPTOR) char image[512]{};
    WINE_MODREF module{false,{0,image,sizeof(image)}};
    IMAGE_IMPORT_DESCRIPTOR list[12]{};
    fg_import_scope scope{nullptr,&module,list,0};
    Imports(std::initializer_list<const char*> names) {
        size_t used=1;
        for(auto name:names){
            assert(used+strlen(name)<sizeof(image));
            list[scope.count++].Name=used;
            strcpy(image+used,name);
            used+=strlen(name)+1;
        }
    }
};
int main(){
    env[L"GRAPHICS_BACKEND"]=L"d3dmetal";
    env[L"Enabled_Metal_FG"]=L"1";
    env[L"METAL_FG401_ASYNC"]=L"1";
    assert(wfGame401::asyncSelected());
    Imports helper{"d3d12.dll","dxgi.dll","user32.dll"};
    Imports partial{"dxgi.dll","amd_fidelityfx_upscaler_dx12.dll"};
    Imports game{"D3D12.DLL","DXGI.DLL","AMD_FidelityFX_Loader_DX12.dll"};
    Imports up{"amd_fidelityfx_upscaler_dx12.dll","dxgi.dll","d3d12.dll"};
    Imports native{"d3d12.dll","dxgi.dll","amd_fidelityfx_loader_dx12.dll",
                    "amd_fidelityfx_framegeneration_dx12.dll"};
    assert(!fg_renderer_imports(nullptr));
    assert(!fg_renderer_imports(&helper.scope) && !fg_renderer_imports(&partial.scope));
    assert(fg_renderer_imports(&game.scope) && fg_renderer_imports(&up.scope));
    assert(!fg_renderer_imports(&native.scope));
    helper.scope.parent=&game.scope;
    assert(fg_renderer_imports(&helper.scope));
    helper.scope.parent=&partial.scope;
    assert(!fg_renderer_imports(&helper.scope)); // never combine unrelated imports
    up.scope.parent=&native.scope;
    assert(!fg_renderer_imports(&up.scope));
    game.module.system=true;
    assert(!fg_renderer_imports(&game.scope));
    game.module.system=false;
    game.list[0].Name=512;
    assert(!fg_renderer_imports(&game.scope));
    Imports plugin{"dxgi.dll"},loader{},scaler{};
    locate(plugin.module,L"C:\\Render\\plugin.dll");
    locate(loader.module,L"C:\\Render\\amd_fidelityfx_loader_dx12.dll");
    locate(scaler.module,L"c:\\RENDER\\amd_fidelityfx_upscaler_dx12.dll");
    loader.module.ldr.Flags=scaler.module.ldr.Flags=LDR_WINE_INTERNAL|LDR_PROCESS_ATTACHED;
    delayedImage=plugin.image;
    auto delay=new(plugin.image+256) IMAGE_DELAYLOAD_DESCRIPTOR[2]{};
    delay->Attributes.AllAttributes=1;
    delay->DllNameRVA=100;
    delay->ImportAddressTableRVA=200;
    delay->ImportNameTableRVA=220;
    strcpy(plugin.image+100,"d3d12.dll");
    assert(!fg_renderer_imports(&plugin.scope));
    loaded[L"amd_fidelityfx_loader_dx12.dll"]=&loader.module;
    assert(!fg_renderer_imports(&plugin.scope));
    loaded[L"amd_fidelityfx_upscaler_dx12.dll"]=&scaler.module;
    assert(fg_renderer_imports(&plugin.scope));
    assert(!fg_renderer_imports(&helper.scope));
    for(auto name:{L"amd_fidelityfx_framegeneration_dx12.dll",
                   L"amd_fidelityfx_framegeneration_swapchain_dx12.dll"}){
        loaded[name]=&native.module;
        assert(!fg_renderer_imports(&plugin.scope));
        loaded.erase(name);
    }
    for(auto flags:{0,LDR_WINE_INTERNAL,LDR_PROCESS_ATTACHED}){
        scaler.module.ldr.Flags=flags;
        assert(!fg_renderer_imports(&plugin.scope));
    }
    scaler.module.ldr.Flags=LDR_WINE_INTERNAL|LDR_PROCESS_ATTACHED;
    locate(plugin.module,L"C:\\Render2\\plugin.dll");
    assert(!fg_renderer_imports(&plugin.scope));
    locate(plugin.module,L"C:\\Render\\plugin.dll");
    plugin.scope.parent=&native.scope;
    assert(!fg_renderer_imports(&plugin.scope));
    plugin.scope.parent=nullptr;
    delaySize--;
    assert(!fg_renderer_imports(&plugin.scope));
    delaySize++;
    assert(fg_renderer_imports(&plugin.scope));
    delayedImage=up.image;
    up.scope.parent=nullptr;
    auto veto=new(up.image+256) IMAGE_DELAYLOAD_DESCRIPTOR[2]{};
    *veto=*delay;
    strcpy(up.image+100,"amd_fidelityfx_framegeneration_swapchain_dx12.dll");
    assert(!fg_renderer_imports(&up.scope));
    strcpy(up.image+100,"user32.dll");
    assert(fg_renderer_imports(&up.scope));
    for(auto name:{L"sample.exe",L"renamed.exe",L"helper.exe"}){
        image=name;
        owner=0;assert(fsrSwitches::nativeFrameGeneration());
        owner=1;assert(fsrSwitches::route()==fsrSwitches::FgRoute::adapter);
        assert(fsrSwitches::adapterState(true)==2);
        assert(fsrSwitches::route()==fsrSwitches::FgRoute::original);
    }
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / 'windows.h').write_text(MOCKS)
            (path / 'admission.cpp').write_text(probe)
            binary = path / 'admission'
            subprocess.run([os.environ.get('HOST_CXX', 'c++'), '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            '-I', path, '-I', ROOT / 'src/runtime', '-I', ROOT / 'src/vendor/fsr-sdk',
                            '-I', ROOT / 'experimental/fg401/game',
                            path / 'admission.cpp', '-o', binary], check=True)
            subprocess.run([binary], check=True, cwd=path)

    def test_upscaling_and_frame_generation_are_independent(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for name in ('fsr4_ffx_provider.cpp', 'fsr_switches.hpp', 'fsr4_ffx_status.hpp'):
                shutil.copyfile(ROOT / 'src/runtime' / name, directory / name)
            for name in ('fsr4_d3d12_context.hpp', 'fsr_native_fg_upgrade.hpp', 'fsr_adapter_trace.hpp'):
                (directory / name).touch()
            (directory / 'windows.h').write_text(MOCKS)
            (directory / 'fsr_original.hpp').write_text(
                'namespace fsrOriginal { std::wstring resolve(const std::wstring&,const wchar_t*,bool&) '
                '{ assert(false); return {}; } }')
            (directory / 'probe.cpp').write_text(TEST)
            binary = directory / 'probe'
            subprocess.run([os.environ.get('HOST_CXX', 'c++'), '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            '-I', directory, '-I', ROOT / 'src/vendor/fsr-sdk', directory / 'probe.cpp',
                            '-o', binary], check=True)
            for upscaler in '01':
                for fg in '01':
                    for adapter in '01':
                        with self.subTest(upscaler=upscaler, fg=fg, adapter=adapter):
                            subprocess.run([binary, upscaler, fg, adapter], check=True, cwd=directory)


if __name__ == '__main__':
    unittest.main()
