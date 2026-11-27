"""Create illustrated Hindi long-form videos with word-timed English captions."""
from __future__ import annotations

import argparse
import asyncio
import fcntl
from difflib import SequenceMatcher
import json
import math
from pathlib import Path
import re
import subprocess
import textwrap
import unicodedata
import wave

import edge_tts
from imageio_ffmpeg import get_ffmpeg_exe

VOICE = "hi-IN-MadhurNeural"
FPS = 24
WIDTH, HEIGHT = 1280, 720
FFMPEG = get_ffmpeg_exe()


def ffmpeg(args, cwd):
    p = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *args], cwd=cwd, capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f"FFmpeg error ({p.returncode}): {p.stderr[-900:]}")


def norm(word):
    return "".join(c for c in unicodedata.normalize("NFC", word) if unicodedata.category(c)[0] in "LMN").casefold()


def words(text):
    return [n for n in (norm(w) for w in text.split()) if n]


async def narrate(chapter, directory):
    text = " ".join(pair[0] for pair in chapter["segments"])
    datafile = directory / "tts-boundaries.json"
    if (directory / "narration.wav").is_file() and datafile.is_file():
        return json.loads(datafile.read_text())
    for attempt in range(2):
        try:
            boundaries = []
            with (directory / "narration.mp3").open("wb") as audio:
                rate=chapter.get('voice_rate','+0%')
                if rate not in {'+0%','-5%','-8%','-10%'}: raise ValueError('Unsupported narration pacing')
                async for event in edge_tts.Communicate(text, VOICE, rate=rate, boundary="WordBoundary").stream():
                    if event["type"] == "audio":
                        audio.write(event["data"])
                    elif event["type"] == "WordBoundary":
                        boundaries.append({"text": event["text"], "start": event["offset"] / 10_000_000,
                                           "end": (event["offset"] + event["duration"]) / 10_000_000})
            if not boundaries: raise RuntimeError("No word timings received from TTS")
            ffmpeg(["-i", "narration.mp3", "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", "narration.wav"], directory)
            datafile.write_text(json.dumps(boundaries, ensure_ascii=False))
            return boundaries
        except Exception:
            if attempt: raise
    raise RuntimeError("Narration failed")


def audio_duration(path):
    with wave.open(str(path), "rb") as stream:
        return stream.getnframes() / stream.getframerate()


def align_segments(segments, events, duration):
    expected = [words(s[0]) for s in segments]
    expected_flat = sum(expected, [])
    actual = []
    for event in events:
        tokens = words(event["text"])
        for i, token in enumerate(tokens):
            step = (event["end"] - event["start"]) / len(tokens)
            actual.append((token, event["start"] + i*step, event["start"] + (i+1)*step))
    matches={}
    for block in SequenceMatcher(a=expected_flat,b=[x[0] for x in actual],autojunk=False).get_matching_blocks():
        for i in range(block.size): matches[block.a+i]=actual[block.b+i]
    matched_ratio=len(matches)/max(1,len(expected_flat))
    print(f"  Hindi word timing alignment: {matched_ratio:.0%}",flush=True)
    if matched_ratio<0.70:
        raise RuntimeError("Insufficient Hindi timing alignment; captions need manual review.")
    bounds=[]; cursor=0
    for token_list in expected:
        indices=[i for i in range(cursor,cursor+len(token_list)) if i in matches]
        if not indices: raise RuntimeError("A narration segment has no matched timing")
        bounds.append([max(0,matches[indices[0]][1]),min(duration,matches[indices[-1]][2])])
        cursor+=len(token_list)
    return bounds


def timing_cues(segments, events, duration, bounds=None):
    if bounds is None: bounds=align_segments(segments,events,duration)
    cues=[]
    for i,(_,translation) in enumerate(segments):
        start,end=bounds[i]
        if i+1<len(bounds): end=min(bounds[i+1][0]-0.03,end+0.22)
        else: end=min(duration,end+0.35)
        if cues: start=max(start,cues[-1][1]+0.03)
        text=translation.strip()
        tokens=text.split()
        count=max(1,math.ceil(len(text)/90))
        while True:
            parts=[" ".join(tokens[round(j*len(tokens)/count):round((j+1)*len(tokens)/count)]) for j in range(count)]
            lines=[textwrap.wrap(part,width=52,break_long_words=False,break_on_hyphens=False) for part in parts]
            if all(1<=len(line)<=2 for line in lines) or count>=len(tokens): break
            count+=1
        chunks=["\n".join(line) for line in lines if line]
        weights=[max(4,len(c.split())) for c in chunks]
        span=max(0.1,end-start); elapsed=0
        for chunk,weight in zip(chunks,weights):
            t0=start+span*elapsed/sum(weights); elapsed+=weight; t1=start+span*elapsed/sum(weights)
            if t1-t0<0.5: raise RuntimeError("An English subtitle is too short to read")
            cues.append((t0,t1,chunk))
    return cues


def srt_time(seconds):
    millis=max(0,round(seconds*1000)); h,rem=divmod(millis,3600000); m,rem=divmod(rem,60000); s,ms=divmod(rem,1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(path,cues):
    path.write_text("\n\n".join(f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{text}" for i,(a,b,text) in enumerate(cues,1))+"\n")


def read_srt(path):
    def seconds(s):
        h,m,rest=s.split(":"); sec,ms=rest.split(",")
        return int(h)*3600+int(m)*60+int(sec)+int(ms)/1000
    cues=[]
    for block in path.read_text().strip().split("\n\n"):
        lines=block.splitlines(); a,b=lines[1].split(" --> ")
        cues.append((seconds(a),seconds(b),"\n".join(lines[2:])))
    return cues


def render_chapter(chapter, image, chapter_dir, duration, index):
    if (chapter_dir/"chapter.mp4").is_file() and (chapter_dir/"rendered.json").is_file(): return
    frames=math.ceil(duration*FPS)
    # Small, deliberate camera drift across each original illustration.
    z=f"1.0+0.045*on/{max(1,frames)}" if index%2 else f"1.045-0.045*on/{max(1,frames)}"
    vf=(f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},"
        f"zoompan=z='{z}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s={WIDTH}x{HEIGHT}:fps={FPS},"
        "subtitles=captions.srt:force_style='FontName=Arial,FontSize=18,PrimaryColour=&H00FFFFFF,"
        "BackColour=&H80000000,OutlineColour=&H66000000,BorderStyle=3,Outline=1,Shadow=0,MarginV=14,Alignment=2'")
    ffmpeg(["-loop","1","-framerate",str(FPS),"-i",str(image),"-i","narration.wav","-filter_threads","2","-vf",vf,
            "-c:v","libx264","-preset","veryfast","-crf","21","-threads","2","-pix_fmt","yuv420p","-r",str(FPS),
            "-c:a","aac","-b:a","128k","-ar","48000","-ac","2","-t",f"{duration:.4f}","-shortest",
            "-movflags","+faststart","chapter.mp4"],chapter_dir)
    (chapter_dir/"rendered.json").write_text(json.dumps({"duration":duration}))


SUBTITLE_FILTER = ("subtitles=captions.srt:force_style='FontName=Arial,FontSize=18,PrimaryColour=&H00FFFFFF,"
                   "BackColour=&H80000000,OutlineColour=&H66000000,BorderStyle=3,Outline=1,Shadow=0,MarginV=14,Alignment=2'")
VIDEO_CODEC = ["-c:v","libx264","-preset","veryfast","-crf","21","-threads","2","-pix_fmt","yuv420p","-r",str(FPS)]
AUDIO_CODEC = ["-c:a","aac","-b:a","128k","-ar","48000","-ac","2"]


def probe_duration(path):
    p=subprocess.run([FFMPEG,"-hide_banner","-i",str(path)],capture_output=True,text=True)
    m=re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)",p.stderr)
    if not m or "Video:" not in p.stderr: raise RuntimeError(f"Not a usable video: {path.name}")
    return int(m[1])*3600+int(m[2])*60+float(m[3])


def render_intro(story, images, out_dir):
    intro_dir=out_dir/"intro"; intro_dir.mkdir(exist_ok=True)
    final=intro_dir/"intro.mp4"
    if final.is_file() and (intro_dir/"rendered.json").exists(): return final
    duration=6
    title_image=story.get("intro_title_image")
    image=(images/(title_image or story["chapters"][0]["image"])).resolve(strict=True)
    title=textwrap.fill(story["english_title"],width=52,break_long_words=False)
    (intro_dir/"title.txt").write_text(title)
    (intro_dir/"disclaimer.txt").write_text("AI-assisted illustrated retelling based on Hindu sacred literature.\nDifferent traditions may vary. Presented with respect.")
    font="/System/Library/Fonts/Supplemental/Arial Bold.ttf"
    vf=f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},zoompan=z='1+0.025*on/{duration*FPS}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s={WIDTH}x{HEIGHT}:fps={FPS}"
    if not title_image:
        vf+=f",drawbox=x=0:y=245:w=iw:h=160:color=black@0.58:t=fill,drawtext=fontfile='{font}':textfile=title.txt:fontcolor=white:fontsize=34:line_spacing=7:x=(w-tw)/2:y=(h-th)/2"
    vf+=f",drawbox=x=0:y=570:w=iw:h=150:color=black@0.8:t=fill,drawtext=fontfile='{font}':textfile=disclaimer.txt:fontcolor=white:fontsize=22:line_spacing=7:x=(w-tw)/2:y=600"
    ffmpeg(["-loop","1","-framerate",str(FPS),"-i",str(image),"-f","lavfi","-i","anullsrc=r=48000:cl=stereo",
            "-filter_threads","2","-vf",vf,*VIDEO_CODEC,*AUDIO_CODEC,"-t",str(duration),"-movflags","+faststart","intro.mp4"],intro_dir)
    (intro_dir/"rendered.json").write_text(json.dumps({"duration":duration}))
    return final


def motion_timeline(chapter, bounds, duration, videos):
    """Assign distinct generated clips to narration segment boundaries (no loops)."""
    groups=chapter.get("motion_shots")
    if not isinstance(groups,list) or len(groups)!=len(chapter["segments"]):
        raise RuntimeError("Motion mode requires one list of generated shots for every bilingual narration segment.")
    cuts=[0.0]+[b[0] for b in bounds[1:]]+[duration]
    timeline=[];seen=set()
    # Round cumulative boundaries to frame indices so the visual timeline covers the audio exactly.
    frame_cuts=[round(t*FPS) for t in cuts];frame_cuts[-1]=math.ceil(duration*FPS)
    for i,group in enumerate(groups):
        if not group: raise RuntimeError("A narration segment is missing its motion clips.")
        start,end=frame_cuts[i],frame_cuts[i+1]
        for j,shot in enumerate(group):
            name=shot if isinstance(shot,str) else shot["file"]
            path=(videos/name).resolve(strict=True)
            if videos.resolve() not in path.parents or path.suffix.lower() not in {".mp4",".mov",".mkv",".webm"}:
                raise RuntimeError("Each motion shot must be a local video within the episode videos folder.")
            if path in seen: raise RuntimeError("Motion footage must not repeat within a chapter.")
            seen.add(path)
            length=(round(start+(end-start)*(j+1)/len(group))-round(start+(end-start)*j/len(group)))/FPS
            if length<=0 or length>12.1: raise RuntimeError("Plan more shots: each cut must be at most about 12 seconds.")
            source_length=probe_duration(path)
            if source_length+0.15<length: raise RuntimeError(f"Shot {path.name} is too short for the assigned dialogue. Generate longer footage; no looping or still-frame padding.")
            timeline.append((path,length))
    return timeline


def render_motion_chapter(chapter, videos, chapter_dir, duration, bounds):
    if (chapter_dir/"chapter.mp4").is_file() and (chapter_dir/"rendered.json").is_file():
        if json.loads((chapter_dir/"rendered.json").read_text()).get("mode")=="motion": return
    timeline=motion_timeline(chapter,bounds,duration,videos)
    cut_dir=chapter_dir/"cuts";cut_dir.mkdir(exist_ok=True)
    for i,(source,length) in enumerate(timeline):
        target=cut_dir/f"shot-{i:03d}.mp4"
        ffmpeg(["-i",str(source),"-filter_threads","2","-vf",f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},fps={FPS}",
                "-an",*VIDEO_CODEC,"-t",f"{length:.4f}",str(target)],chapter_dir)
    (chapter_dir/"motion-concat.txt").write_text("\n".join(f"file 'cuts/shot-{i:03d}.mp4'" for i in range(len(timeline)))+"\n")
    ffmpeg(["-f","concat","-safe","0","-i","motion-concat.txt","-i","narration.wav","-filter_threads","2","-vf",SUBTITLE_FILTER,
            *VIDEO_CODEC,*AUDIO_CODEC,"-t",f"{duration:.4f}","-shortest","-movflags","+faststart","chapter.mp4"],chapter_dir)
    (chapter_dir/"rendered.json").write_text(json.dumps({"duration":duration,"mode":"motion","shot_count":len(timeline)}))


def cinematic_timeline(chapter,bounds,duration,images):
    """Free local camera animation, with cuts on actual spoken segment boundaries."""
    groups=chapter.get("cinematic_shots")
    if not isinstance(groups,list) or len(groups)!=len(chapter["segments"]):
        raise RuntimeError("Cinematic mode requires a shot list for each narration segment.")
    times=[0.0]+[b[0] for b in bounds[1:]]+[duration]
    frames=[round(t*FPS) for t in times];frames[-1]=math.ceil(duration*FPS)
    timeline=[]
    motions=("push","pan-right","pull","pan-left","tilt-up","tilt-down")
    for i,group in enumerate(groups):
        if not group: raise RuntimeError("Every narration segment needs relevant scene art.")
        start,end=frames[i],frames[i+1]
        count=max(len(group),math.ceil((end-start)/(FPS*8)))
        for j in range(count):
            raw=group[min(len(group)-1,j*len(group)//count)]
            shot={"file":raw} if isinstance(raw,str) else dict(raw)
            path=(images/shot["file"]).resolve(strict=True)
            if images.resolve() not in path.parents or path.suffix.lower() not in {".png",".jpg",".jpeg",".webp"}:
                raise RuntimeError("Cinematic shot must refer to an original local image.")
            length_frames=round(start+(end-start)*(j+1)/count)-round(start+(end-start)*j/count)
            if length_frames<=0: raise RuntimeError("Invalid cinematic cut length")
            shot["path"]=path;shot["frames"]=length_frames
            if len(group)<count or "motion" not in shot: shot["motion"]=motions[len(timeline)%len(motions)]
            if shot.get("foreground"):
                foreground=(images/shot["foreground"]).resolve(strict=True)
                if images.resolve() not in foreground.parents or foreground.suffix.lower()!=".png":
                    raise RuntimeError("Parallax foreground must be a local transparent PNG.")
                shot["foreground_path"]=foreground
            timeline.append(shot)
    return timeline


def camera_filter(shot):
    frames=shot["frames"]; mode=shot["motion"]
    p=f"(0.5-0.5*cos(PI*on/{max(1,frames-1)}))"
    # Oversample the still for smooth, subpixel-looking camera moves at HD output.
    x="0.5";y="0.5"
    if mode=="push": z=f"1.045+0.145*{p}"
    elif mode=="pull": z=f"1.19-0.14*{p}"
    elif mode=="pan-right": z="1.16";x=f"0.08+0.84*{p}"
    elif mode=="pan-left": z="1.16";x=f"0.92-0.84*{p}"
    elif mode=="tilt-up": z="1.13";y=f"0.93-0.86*{p}"
    elif mode=="tilt-down": z="1.13";y=f"0.07+0.86*{p}"
    else: raise RuntimeError(f"Unknown animated camera mode: {mode}")
    return (f"scale={WIDTH*2}:{HEIGHT*2}:force_original_aspect_ratio=increase,crop={WIDTH*2}:{HEIGHT*2},"
            f"zoompan=z='{z}':x='(iw-iw/zoom)*({x})':y='(ih-ih/zoom)*({y})':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS}")


def atmosphere_filter(kind):
    if kind not in {"dust","water-glints","sky-sparks","embers","none",None}: raise RuntimeError("Unknown atmosphere effect")
    if kind in {"none",None}: return ""
    # Subtle drifting reflected-light particles, animated independently of the camera.
    font="/System/Library/Fonts/Supplemental/Arial Bold.ttf"
    color="0xFFF1B2" if kind in {"dust","embers"} else "0xE7F6FF"
    positions=[(140,220,19,-9),(470,420,-22,-8),(800,190,16,12),(1040,500,-17,-15),(320,110,12,7)]
    if kind=="water-glints": positions=[(150,540,26,-4),(490,580,-19,4),(820,490,24,2),(1000,605,-22,-5)]
    if kind=="embers": positions=[(150,580,15,-24),(410,520,-12,-20),(780,550,15,-26),(1010,610,-18,-25)]
    return "".join(f",drawtext=fontfile='{font}':text='·':fontsize={16+i%3*5}:fontcolor={color}@0.28:x='{x}+({vx})*t':y='{y}+({vy})*t':alpha='0.20+0.14*sin(t*1.4+{i})'" for i,(x,y,vx,vy) in enumerate(positions))


def render_cinematic_shot(shot,target,chapter_dir):
    duration=shot["frames"]/FPS
    cam=camera_filter(shot);atmos=atmosphere_filter(shot.get("atmosphere","none"))
    if shot.get("foreground_path"):
        scale=float(shot.get("foreground_scale",0.55));pos=shot.get("position",[0.5,0.8])
        if not (0.15<=scale<=0.85 and len(pos)==2 and all(0<=float(v)<=1 for v in pos)):
            raise RuntimeError("Invalid parallax foreground placement")
        # Independent foreground drift creates a real two-layer parallax composite.
        fg=f"[1:v]scale={round(WIDTH*scale)}:-1,format=rgba[fg]"
        graph=(f"[0:v]{cam}[bg];{fg};[bg][fg]overlay=x='(W-w)*{float(pos[0])}+9*sin(t*0.65)':"
               f"y='(H-h)*{float(pos[1])}+6*sin(t*0.42)':shortest=1{atmos}[v]")
        args=["-i",str(shot["path"]),"-loop","1","-framerate",str(FPS),"-i",str(shot["foreground_path"]),"-filter_complex",graph,"-map","[v]"]
    else:
        args=["-i",str(shot["path"]),"-vf",cam+atmos]
    ffmpeg([*args,"-filter_threads","2","-an",*VIDEO_CODEC,"-t",f"{duration:.4f}",str(target)],chapter_dir)


def render_cinematic_chapter(chapter,images,chapter_dir,duration,bounds):
    if (chapter_dir/"chapter.mp4").is_file() and (chapter_dir/"rendered.json").is_file():
        if json.loads((chapter_dir/"rendered.json").read_text()).get("mode")=="cinematic": return
    timeline=cinematic_timeline(chapter,bounds,duration,images)
    cut_dir=chapter_dir/"cinematic-cuts";cut_dir.mkdir(exist_ok=True)
    for i,shot in enumerate(timeline): render_cinematic_shot(shot,cut_dir/f"shot-{i:03d}.mp4",chapter_dir)
    (chapter_dir/"cinematic-concat.txt").write_text("\n".join(f"file 'cinematic-cuts/shot-{i:03d}.mp4'" for i in range(len(timeline)))+"\n")
    ffmpeg(["-f","concat","-safe","0","-i","cinematic-concat.txt","-i","narration.wav","-filter_threads","2","-vf",SUBTITLE_FILTER,
            *VIDEO_CODEC,*AUDIO_CODEC,"-t",f"{duration:.4f}","-shortest","-movflags","+faststart","chapter.mp4"],chapter_dir)
    (chapter_dir/"rendered.json").write_text(json.dumps({"duration":duration,"mode":"cinematic","shot_count":len(timeline)}))


async def plan_motion(story_path,out_dir):
    """Generate the narration and calculate exact, dialogue-linked shot lengths before paying for footage."""
    story=json.loads(story_path.read_text());out_dir.mkdir(parents=True,exist_ok=True);chapters=[]
    for idx,ch in enumerate(story["chapters"],1):
        d=out_dir/f"chapter-{idx:02d}";d.mkdir(exist_ok=True)
        events=await narrate(ch,d);duration=audio_duration(d/"narration.wav");bounds=align_segments(ch["segments"],events,duration)
        times=[0.0]+[b[0] for b in bounds[1:]]+[duration]
        groups=[]
        for i,pair in enumerate(ch["segments"]):
            span=times[i+1]-times[i];count=max(1,math.ceil(span/10))
            groups.append({"segment_index":i,"hindi":pair[0],"english":pair[1],"start_seconds":round(times[i],3),"end_seconds":round(times[i+1],3),"shots":count,"seconds_per_shot":round(span/count,3),"suggested_generated_seconds_each":max(3,math.ceil(span/count+0.15))})
        chapters.append({"chapter_index":idx,"label":ch["label"],"duration_seconds":duration,"segments":groups})
    plan={"chapters":chapters,"total_narration_seconds":sum(c["duration_seconds"] for c in chapters),"total_shots":sum(g["shots"] for c in chapters for g in c["segments"]),"total_requested_seconds":sum(g["shots"]*g["suggested_generated_seconds_each"] for c in chapters for g in c["segments"])}
    (out_dir/"motion-plan.json").write_text(json.dumps(plan,indent=2,ensure_ascii=False))
    print(f"Motion plan: {plan['total_shots']} clips; {plan['total_requested_seconds']} generated seconds. No video-provider calls have been made.")


async def main(story_path,out_dir):
    story=json.loads(story_path.read_text()); chapters=story["chapters"]
    if len(chapters)<10: raise RuntimeError("At least ten distinct illustrated chapters are required.")
    images=story_path.parent/"images"; out_dir.mkdir(parents=True,exist_ok=True)
    all_cues=[]; chapter_marks=[]; total=0; files=[]
    motion=story.get("visual_mode")=="motion"
    cinematic=story.get("visual_mode")=="cinematic"
    if motion or cinematic or story.get("intro_enabled"):
        intro=render_intro(story,images,out_dir);files.append(intro);chapter_marks.append({"label":"Title and disclaimer","seconds":0});total=probe_duration(intro)
    narration_total=0
    for index,chapter in enumerate(chapters,1):
        print(f"Chapter {index}/{len(chapters)}: {chapter['label']}",flush=True)
        directory=out_dir/f"chapter-{index:02d}"; directory.mkdir(exist_ok=True)
        image=(images/chapter["image"]).resolve(strict=True)
        events=await narrate(chapter,directory)
        duration=audio_duration(directory/"narration.wav")
        bounds=align_segments(chapter["segments"],events,duration) if motion or cinematic else None
        if (directory/"rendered.json").exists() and (directory/"captions.srt").exists():
            cues=read_srt(directory/"captions.srt")
        else:
            cues=timing_cues(chapter["segments"],events,duration,bounds)
            write_srt(directory/"captions.srt",cues)
        if motion: render_motion_chapter(chapter,story_path.parent/"videos",directory,duration,bounds)
        elif cinematic: render_cinematic_chapter(chapter,images,directory,duration,bounds)
        else: render_chapter(chapter,image,directory,duration,index)
        chapter_marks.append({"label":chapter["label"],"seconds":round(total)})
        all_cues.extend((a+total,b+total,text) for a,b,text in cues)
        total+=duration; narration_total+=duration; files.append(directory/"chapter.mp4")
        print(f"  Complete: {duration:.1f}s; total {total/60:.1f} min",flush=True)
    # The viewer-facing duration includes the short title/disclaimer, not padding.
    # The narration itself must still make up almost the entire ten-minute minimum.
    if total<=600 or narration_total<590:
        raise RuntimeError(f"Complete duration {total/60:.2f} min is below the requested 10+ minutes.")
    (out_dir/"clips.txt").write_text("\n".join(f"file '{p.relative_to(out_dir)}'" for p in files)+"\n")
    ffmpeg(["-f","concat","-safe","0","-i","clips.txt","-c","copy","-movflags","+faststart","final.mp4"],out_dir)
    write_srt(out_dir/"english-captions.srt",all_cues)
    result={"video":str(out_dir/"final.mp4"),"captions":str(out_dir/"english-captions.srt"),"duration_seconds":total,"chapters":chapter_marks,
            "title":story["title"],"sources":story["sources"],"language":"hi","caption_language":"en","visuals":"original AI motion clips" if motion else "original AI illustrations with local cinematic camera and layered animation" if cinematic else "original AI illustrations"}
    (out_dir/"result.json").write_text(json.dumps(result,indent=2,ensure_ascii=False))
    print(f"Finished: {total/60:.2f} minutes; {out_dir/'final.mp4'}",flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--story",required=True,type=Path);p.add_argument("--out",required=True,type=Path)
    p.add_argument("--plan-motion",action="store_true")
    a=p.parse_args()
    with (Path(__file__).resolve().parent.parent/".render.lock").open("a") as lock:
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise SystemExit("Another render is running. Defer this episode.")
        asyncio.run((plan_motion if a.plan_motion else main)(a.story.resolve(),a.out.resolve()))
