// Separate from timed runs. Both graphs read the same input textures and
// maintain independent history. Compare raw bytes before any display transform.
#pragma once

static void movingScene(Test& test, unsigned frame) {
    const unsigned w=test.c.renderW, h=test.c.renderH;
    std::vector<_Float16> color(w*h*4), motion(w*h*2);
    std::vector<float> depth(w*h);
    const int t=int(frame);
    const int left=int(w)/8+19*t;
    for (unsigned y=0;y<h;y++) for (unsigned x=0;x<w;x++) {
        int u=int(x)-left, v=int(y)-int(h/3)+t;
        const bool front=u>=0 && u<int(w/3) && v>=0 && v<int(h/3);
        const unsigned a=front ? unsigned(u) : x+3*frame;
        const unsigned b=front ? unsigned(v) : y+frame;
        size_t i=y*w+x;
        color[i*4]=(a%127)/80.f;
        color[i*4+1]=(b%59)/32.f;
        color[i*4+2]=((a/5)^(b/3))&1 ? (front?3.5f:.65f) : .007f;
        color[i*4+3]=1;
        depth[i]=front?.97f:.03f;
        motion[i*2]=front?-19.f:3.f;
        motion[i*2+1]=1.f;
    }
    float exposure[]={frame<4?.75f:1.75f,0.f};
    test.c.jitter[0]=((frame*3)%8+.5f)/8-.5f;
    test.c.jitter[1]=((frame*5)%9+.5f)/9-.5f;
    MTLRegion region=MTLRegionMake2D(0,0,w,h);
    [test.color replaceRegion:region mipmapLevel:0 withBytes:color.data() bytesPerRow:w*8];
    [test.depth replaceRegion:region mipmapLevel:0 withBytes:depth.data() bytesPerRow:w*4];
    [test.mv replaceRegion:region mipmapLevel:0 withBytes:motion.data() bytesPerRow:w*4];
    [test.exposure replaceRegion:MTLRegionMake2D(0,0,1,1) mipmapLevel:0 withBytes:exposure bytesPerRow:8];
}

static void checkTexture(Texture a, Texture b, unsigned bytes, NSString *label, unsigned frame) {
    check(a!=b && a.width==b.width && a.height==b.height && a.pixelFormat==b.pixelFormat,
          @"Invalid comparison textures");
    const size_t stride=a.width*bytes;
    std::vector<uint8_t> x(stride*a.height), y(x.size());
    MTLRegion region=MTLRegionMake2D(0,0,a.width,a.height);
    [a getBytes:x.data() bytesPerRow:stride fromRegion:region mipmapLevel:0];
    [b getBytes:y.data() bytesPerRow:stride fromRegion:region mipmapLevel:0];
    if (memcmp(x.data(),y.data(),x.size())) {
        size_t i=std::mismatch(x.begin(),x.end(),y.begin()).first-x.begin();
        check(false,[NSString stringWithFormat:@"%@ frame %u differs at byte %zu",label,frame,i]);
    }
}

static Buffer snapshot(Test& test) {
    Buffer copy=[test.queue.device newBufferWithLength:test.scratch.length options:MTLResourceStorageModeShared];
    check(copy!=nil,@"Cannot allocate tensor comparison buffer");
    auto cb=[test.queue commandBuffer];
    auto blit=[cb blitCommandEncoder];
    [blit copyFromBuffer:test.scratch sourceOffset:0 toBuffer:copy destinationOffset:0 size:copy.length];
    [blit endEncoding]; [cb commit]; [cb waitUntilCompleted];
    check(cb.status==MTLCommandBufferStatusCompleted,@"Cannot read tensor outputs");
    return copy;
}

static void checkTensors(Test& a, Test& b) {
    auto x=snapshot(a),y=snapshot(b);
    // At graph end, these four planes are the live pass2, pass1 (skip)
    // and pass3 outputs. Ignore inactive padding outside each valid tensor.
    for (size_t base:{0u,8342464u,33273664u,66547328u}) {
        const bool low=base<33273664;
        const size_t stride=low ? 15392 : 30752, w=low?860:1720, h=low?360:720;
        for (size_t row=0;row<h;row++) {
            size_t start=base+(row+1)*stride+16;
            check(start+16*w<=x.length && start+16*w<=y.length,@"Bad tensor layout");
            if (memcmp((char*)x.contents+start,(char*)y.contents+start,16*w))
                check(false,[NSString stringWithFormat:@"Tensor at %zu differs on row %zu",base,row]);
        }
    }
}

static NSDictionary *verifyMotion(Test& a,Test& b) {
    check(a.history!=b.history && a.recurrent!=b.recurrent && a.scratch!=b.scratch,@"Shared temporal state");
    b.color=a.color; b.mv=a.mv; b.depth=a.depth; b.exposure=a.exposure;
    NSMutableArray *hashes=[NSMutableArray array];
    for(unsigned i=0;i<12;i++) @autoreleasepool {
        movingScene(a,i);
        b.c=a.c;
        a.poison(); b.poison();
        a.run(i==0 || i==8);
        b.run(i==0 || i==8);
        auto x=a.read(),y=b.read();
        check(!memcmp(x.data(),y.data(),x.size()*sizeof(_Float16)),
              [NSString stringWithFormat:@"Output mismatch at frame %u",i]);
        [hashes addObject:Test::imageHash(x)];
        checkTexture(a.history,b.history,8,@"History",i);
        checkTexture(a.recurrent,b.recurrent,4,@"Recurrent",i);
        if (i==0 || i==7) checkTensors(a,b);
    }
    check([NSSet setWithArray:hashes].count==12,@"Expected distinct frames");
    return @{@"input":@[@(a.c.renderW),@(a.c.renderH)],@"matched_rgba16f":hashes,
             @"matched_history":@12,@"matched_recurrent":@12,@"matched_tensor_planes":@8};
}
