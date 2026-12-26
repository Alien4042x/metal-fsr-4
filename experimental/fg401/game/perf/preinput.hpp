 // No camera/object transform is used in CloudVS/CloudPS. Submit these pixels
 // early, then sample the camera before *both* draws which use its transform.
 ID3D12PipelineState* motionOnly=nullptr;
 bool earlySky=false,asyncHud=false;
 float cameraX=0,prevX=0;
 // This fixture has two allocators and two lists on the same queue.
 // Do not reset the scene allocator before the existing post-HUD fence.
 void submitWithoutDrain(){
  need(!pending&&list!=hudList&&allocator!=hudAllocator,"independent HUD submission");
  check(list->Close(),"scene close before HUD");
  ID3D12CommandList* batch[]={list};
  pending=true;
  q->ExecuteCommandLists(1,batch);
 }
 void skyBeforeInput(){
  fsr.jitter();
  check(allocator->Reset(),"sky allocator");check(list->Reset(allocator,cloudPSO),"sky list");
  auto colorHandle=rtv->GetCPUDescriptorHandleForHeapStart();colorHandle.ptr+=2*rtvStep;
  auto depthHandle=dsv->GetCPUDescriptorHandleForHeapStart();
  depthHandle.ptr+=d->GetDescriptorHandleIncrementSize(D3D12_DESCRIPTOR_HEAP_TYPE_DSV);
  const float bg[]={.035f,.05f,.08f,1};
  list->ClearRenderTargetView(colorHandle,bg,0,nullptr);
  list->ClearDepthStencilView(depthHandle,D3D12_CLEAR_FLAG_DEPTH,0,0,0,nullptr);
  list->OMSetRenderTargets(1,&colorHandle,FALSE,&depthHandle);
  D3D12_VIEWPORT vp={0,0,float(RW),float(RH),0,1};D3D12_RECT sc={0,0,LONG(RW),LONG(RH)};
  list->RSSetViewports(1,&vp);list->RSSetScissorRects(1,&sc);
  list->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
  list->SetGraphicsRootSignature(root);
  const float settings[sceneConstantCount]={0,float(W)/H,0,0,fsr.jx,fsr.jy,float(RW),float(RH)};
  list->SetGraphicsRoot32BitConstants(0,sceneConstantCount,settings,0);
  list->DrawInstanced(3,1,0,0);
  finish(); // also guards allocator and the depth/color targets reused below
 }
