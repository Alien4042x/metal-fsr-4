// Diagnostics only. Each sampled pass has its own encoder. Never use these
// runs for an end-to-end comparison or sum the per-pass times.
struct PassCounters {
    id<MTLCounterSampleBuffer> samples=nil;
    void init(id<MTLDevice> device) {
        require([device supportsCounterSampling:MTLCounterSamplingPointAtStageBoundary],"counter support");
        for(id<MTLCounterSet> set in device.counterSets) {
            if(![set.name isEqualToString:MTLCommonCounterSetTimestamp])continue;
            auto d=[MTLCounterSampleBufferDescriptor new];
            d.counterSet=set;
            d.storageMode=MTLStorageModeShared;
            d.sampleCount=2*earlyCount;
            NSError* error=nil;
            samples=[device newCounterSampleBufferWithDescriptor:d error:&error];
            if(!samples)fprintf(stderr,"Counters %.300s\n",error.localizedDescription.UTF8String);
            break;
        }
        require(samples!=nil,"timestamp counters");
    }
    id<MTLComputeCommandEncoder> encoder(id<MTLCommandBuffer> cb,unsigned offset) {
        auto desc=[MTLComputePassDescriptor computePassDescriptor];
        auto attachment=desc.sampleBufferAttachments[0];
        attachment.sampleBuffer=samples;
        attachment.startOfEncoderSampleIndex=2*offset;
        attachment.endOfEncoderSampleIndex=2*offset+1;
        return [cb computeCommandEncoderWithDescriptor:desc];
    }
    void report(unsigned frame,unsigned firstPass,unsigned n) {
        NSData* data=[samples resolveCounterRange:NSMakeRange(0,2*n)];
        require(data && data.length==2*n*sizeof(MTLCounterResultTimestamp),"timestamps");
        auto t=static_cast<const MTLCounterResultTimestamp*>(data.bytes);
        std::string row="CUBE_PASS frame="+std::to_string(frame)+" first="+std::to_string(firstPass)+" ticks=";
        for(unsigned i=0;i<n;++i) {
            const auto start=t[2*i].timestamp, end=t[2*i+1].timestamp;
            require(start>0 && end>start && end!=MTLCounterErrorValue,"invalid timestamp");
            if(i)row+=',';
            row+=std::to_string(end-start);
        }
        fprintf(stderr,"%s\n",row.c_str());
    }
};
