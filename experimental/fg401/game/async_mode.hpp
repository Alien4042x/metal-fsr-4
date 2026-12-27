#pragma once
// Only the opt-in game build. Never modify the Steam process or bottle.
namespace wfGame401 {
inline bool asyncSelected(){
    static const bool result=[]{
        wchar_t exe[4096]{},option[2]{};
        auto n=GetModuleFileNameW(nullptr,exe,4096);
        const auto* name=n&&n<4096?std::wcsrchr(exe,L'\\'):nullptr;
        if(!name)return false;
        const bool game=!_wcsicmp(name+1,L"KingdomCome.exe");
        if(!game&&_wcsicmp(name+1,L"profile-cube.exe"))return false;
        n=GetEnvironmentVariableW(L"METAL_FG401_ASYNC",option,2);
        const bool active=n==1&&option[0]==L'1';
        if(n && (!active || !game))return active;
        if(!game)return false;
        // Steam may still own the previous run's environment. A one-shot
        // launch can redirect just this child to a private run directory.
        wchar_t trace[4096]{};
        n=GetEnvironmentVariableW(L"METAL_FG_TRACE_PATH",trace,4096);
        if(!n||n>=4096)return active;
        std::wstring dir(trace,n);
        const auto slash=dir.find_last_of(L'\\');
        if(slash==std::wstring::npos||dir.substr(slash+1)!=L"dxgi.log")return active;
        dir.resize(slash+1);
        const auto valid=[](const std::wstring& path,bool folder){
            DWORD attr=GetFileAttributesW(path.c_str());
            return attr!=INVALID_FILE_ATTRIBUTES&&!(attr&FILE_ATTRIBUTE_REPARSE_POINT)&&
                   bool(attr&FILE_ATTRIBUTE_DIRECTORY)==folder;
        };
        if(active){
            // Steam already has async FG enabled. Redirect only this KCD2
            // process, and only while a private launch marker exists.
            const bool ui=valid(dir+L"ui-run",true)&&valid(dir+L"ui-run\\enable",false);
            dir+=ui?L"ui-run\\":L"pace-run\\";
            if(valid(dir,true)&&valid(dir+L"enable",false)&&valid(dir+L"triplet",true)&&
               dir.size()+32<MAX_PATH) {
                need(SetEnvironmentVariableW(L"METAL_FG_TRACE_PATH",(dir+L"dxgi.log").c_str())&&
                     SetEnvironmentVariableW(L"METAL_FG_PRESENT_LOG",(dir+L"cadence.csv").c_str())&&
                     SetEnvironmentVariableW(L"METAL_FG401_TRIPLET_DIR",(dir+L"triplet").c_str())&&
                     SetEnvironmentVariableW(L"METAL_FG401_UI_CORRECTION",ui?L"1":L"0")&&
                     SetEnvironmentVariableW(L"METAL_FG401_LATENCY",ui?L"0":L"1"),"private FG session");
            }
            return true;
        }
        dir+=L"async-run\\";
        if(!valid(dir,true)||!valid(dir+L"enable",false)||!valid(dir+L"tail",true)||
           !valid(dir+L"tail\\game.dylib",false)||dir.size()+12>=MAX_PATH)return false;
        return SetEnvironmentVariableW(L"METAL_FG_TRACE_PATH",(dir+L"dxgi.log").c_str())&&
               SetEnvironmentVariableW(L"METAL_FG_PRESENT_LOG",(dir+L"cadence.csv").c_str())&&
               SetEnvironmentVariableW(L"WF_FG401_TAIL_LIB",(L"\\??\\"+dir+L"tail\\game.dylib").c_str())&&
               SetEnvironmentVariableW(L"METAL_FG401_ASYNC",L"1");
    }();
    return result;
}
}
