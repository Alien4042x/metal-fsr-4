#pragma once
// The compute descriptor (including the compiled function and its options)
// is the cache key. Never count a hit when Metal silently recompiles a miss.
struct GameArchive {
    id<MTLDevice> device;
    NSURL *url;
    id<MTLBinaryArchive> existing=nil, building=nil;
    unsigned hits=0, misses=0;
    bool ok=true;
    explicit GameArchive(id<MTLDevice> dev, NSString* folder):device(dev) {
        if (!folder) return;
        url=[NSURL fileURLWithPath:[folder stringByAppendingPathComponent:@"game-fast-v1.metalarc"]];
        MTLBinaryArchiveDescriptor* desc=[MTLBinaryArchiveDescriptor new];
        if ([[NSFileManager defaultManager] fileExistsAtPath:url.path]) {
            desc.url=url;
            NSError* error=nil;
            existing=[dev newBinaryArchiveWithDescriptor:desc error:&error];
            if (!existing) fprintf(stderr,"FG401_ARCHIVE invalid %.160s\n",error.localizedDescription.UTF8String);
        }
        if (!existing) {
            desc.url=nil;
            building=[dev newBinaryArchiveWithDescriptor:desc error:nil];
        }
    }
    id<MTLComputePipelineState> load(id<MTLFunction> fn,NSError** error) {
        MTLComputePipelineDescriptor* desc=[MTLComputePipelineDescriptor new];
        desc.computeFunction=fn;
        if(existing) {
            desc.binaryArchives=@[existing];
            NSError* err=nil;
            auto p=[device newComputePipelineStateWithDescriptor:desc
                options:MTLPipelineOptionFailOnBinaryArchiveMiss reflection:nil error:&err];
            if(p) {++hits;return p;}
            desc.binaryArchives=@[];
        }
        ++misses;
        id<MTLBinaryArchive> archive=existing?existing:building;
        if(archive && ok) {
            ok=[archive addComputePipelineFunctionsWithDescriptor:desc error:nil];
            if(ok) desc.binaryArchives=@[archive];
        }
        auto p=[device newComputePipelineStateWithDescriptor:desc options:MTLPipelineOptionNone
                                               reflection:nil error:error];
        if(!p) {
            ok=false;
            return [device newComputePipelineStateWithFunction:fn error:error];
        }
        return p;
    }
    void save() {
        bool written=false;
        id<MTLBinaryArchive> archive=existing?existing:building;
        if (archive && ok && misses) {
            NSString *tmp=[url.path stringByAppendingFormat:@".%@.tmp",[NSUUID UUID].UUIDString];
            auto dst=[NSURL fileURLWithPath:tmp];
            if([archive serializeToURL:dst error:nil])
                written=rename(tmp.fileSystemRepresentation,url.path.fileSystemRepresentation)==0;
            if(!written)[[NSFileManager defaultManager] removeItemAtURL:dst error:nil];
        }
        fprintf(stderr,"FG401_ARCHIVE hits=%u misses=%u saved=%d\n",hits,misses,int(written));
    }
};
