"""DRS fixture for profile_fg_test.py, one fixed output and one pair of contexts."""
import re

from native_cube import need


# The first size is also the physical allocation and the declared maximum.
# One isolated change, then a burst of per-frame changes, then a stable tail.
PERCENT = [50] * 5 + [47] * 4 + [45, 43, 41, 39, 42] + [44] * 10
# The second consecutive cut suppresses interpolation, as do the next two
# unchanged frames after the final cut. This is an independent expected trace.
ORIGINAL = range(10, 17)


def schedule(dimensions):
    w, h = (int(dimensions['WF_CUBE_' + key]) for key in ('WIDTH', 'HEIGHT'))
    need(w >= 1280 and h >= 720 and not ((w | h) & 1), 'DRS needs an even FG output of at least 1280x720')
    return [(w * p // 100, h * p // 100) for p in PERCENT]


def scene(source, dimensions):
    sizes = ','.join(f'{{{w},{h}}}' for w, h in schedule(dimensions))
    # Keep the original textures alive. The same per-frame dimensions drive
    # the viewport, scissor, camera, motion scale and FFX dispatch descriptor.
    before = r'''
   static constexpr unsigned active[][2]={SIZES};
   need(frames<sizeof(active)/sizeof(*active)&&s.fsr.context==initialContext,"DRS context lifetime");
   RW=active[frames][0];RH=active[frames][1];
   if(frames && RW!=active[frames-1][0]){
    ffxQueryDescUpscaleGetJitterPhaseCount phase{};
    phase.header.type=FFX_API_QUERY_DESC_TYPE_UPSCALE_GETJITTERPHASECOUNT;
    phase.renderWidth=RW;phase.displayWidth=W;phase.pOutPhaseCount=&s.fsr.phaseCount;
    need(!s.fsr.query(&s.fsr.context,&phase.header)&&s.fsr.phaseCount>0,"DRS jitter phases");
   }
'''.replace('SIZES', sizes)
    edits = [
        ('desc.maxRenderSize={RW,RH};', '''desc.maxRenderSize={RW,RH};
  desc.flags|=FFX_UPSCALE_ENABLE_DYNAMIC_RESOLUTION;
  printf("DRS_CONTEXT dynamic=%u maximum=%ux%u\\n",
         unsigned(bool(desc.flags&FFX_UPSCALE_ENABLE_DYNAMIC_RESOLUTION)),RW,RH);'''),
        ('flags=0x9 color=', 'flags=0x49 color='),
        ('const auto start=Clock::now();auto previous=start;',
         'const auto initialContext=s.fsr.context;const auto start=Clock::now();auto previous=start;'),
        ('   s.frame(angle,history,capture,16.667f,reset,menuOpen);',
         before + '   s.frame(angle,history,capture,16.667f,reset,menuOpen);\n'
                  '   need(s.fsr.context==initialContext,"DRS replaced the upscaler context");'),
    ]
    for old, new in edits:
        need(source.count(old) == 1, 'DRS fixture changed: ' + old)
        source = source.replace(old, new)
    return delayed_capture(source, ORIGINAL.stop)


def delayed_capture(source, frame):
    # Triplet::triggered() waits 32 ms between filesystem polls, even when
    # the previous poll found no trigger. Pause only the diagnostic run,
    # after the preceding phase has drained and before this reset frame.
    call = '   s.frame(angle,history,capture,16.667f,reset,menuOpen);'
    need(source.count(call) == 1, 'triplet trigger location changed')
    trigger = r'''
   if(frames==ARM_AT && GetEnvironmentVariableW(L"METAL_FG401_TRIPLET_DIR",nullptr,0)){
    auto trigger=_wfopen((base+L"\\triplet\\capture.trigger").c_str(),L"wbx");
    need(trigger && fclose(trigger)==0,"delayed triplet trigger");
    Sleep(64);
    printf("CUBE_TRIPLET_ARM frame=%u\n",frames);
   }
'''.replace('ARM_AT', str(frame))
    return source.replace(call, trigger + call)


def admissions(plan):
    # The first suppressed frame consumes a single SDK id to disable FG.
    return [(str(i if i < ORIGINAL.start else i - len(ORIGINAL) + 1), f'{rw}x{rh}')
            for i, (rw, rh) in enumerate(plan) if i not in ORIGINAL][:12]


def check(log, trace, frames, plan):
    total = len(plan)
    generated = total - len(ORIGINAL)
    need(re.findall(r'DRS_CONTEXT dynamic=1 maximum=(\d+)x(\d+)', log) ==
         [(str(plan[0][0]), str(plan[0][1]))], 'missing dynamic upscaler context')
    need('DORMANT_CONTEXT_' not in log and log.count('CONTEXT_CREATE_BEGIN ') == 1 and
         log.count('CONTEXT_DESTROY count=1 ') == 1 and
         log.count(' contexts_created=1 contexts_destroyed=1 ') == 1 and
         trace.count(' CONTEXT version=4.0.2 ') == 1, 'unexpected DRS context lifetime')
    inputs = re.findall(r'KCD_INPUTS frame=(\d+) render=(\d+x\d+) ', log)
    need(inputs == [(str(i), f'{w}x{h}') for i, (w, h) in enumerate(plan)],
         f'wrong DRS dispatch extents: {inputs}')
    need(len(frames) == total and all(
        [int(row[k]) for k in ('context_creates', 'context_destroys', 'reset', 'outstanding')] ==
        [1, 0, int(i == 0), 0] for i, row in enumerate(frames)), 'DRS reset, context or queue mismatch')
    need(re.findall(r' HISTORY action=(\w+) held=(\d+) [^\n]*?generated=(\d+)', trace) ==
         [('original', '1', str(ORIGINAL.start)), ('resume', str(len(ORIGINAL)), str(ORIGINAL.start))],
         'unexpected DRS pause or resume')
    need(f' CAMERA_UPLOAD frames={generated} misses=0 ' in trace, 'incomplete DRS camera data')
    need(re.findall(r'BACKEND_DRAIN phase=0 hr=00000000 count=(\d+) stats_hr=00000000 stats_count=(\d+) ', log)
         == [(str(total + generated), str(total + generated))], 'unexpected DRS presentation count')
    return dict(dynamic_resolution=True, render_sizes=plan, original_only=list(ORIGINAL),
                resumed_at=ORIGINAL.stop, upscaler_contexts=1, fg_contexts=1, presents=total + generated)


def check_pixels(stats, *, phase=None, frames_per_phase=None):
    data = stats['metadata']
    if phase is None:
        reset_id = ORIGINAL.start + 1
        last_id = len(PERCENT) - len(ORIGINAL)
    else:
        reset_id = phase * frames_per_phase
        last_id = reset_id + frames_per_phase - 1
    need(reset_id < data['previous_id'] < data['current_id'] <= last_id,
         f'triplet must follow reset {reset_id} and finish by {last_id}, got '
         f"{data['previous_id']}, {data['current_id']}")
    need(stats['black_only_in_generated'] == 0, 'black pixels introduced by interpolation')
