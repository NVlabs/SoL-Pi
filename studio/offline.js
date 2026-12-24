// Reuse video files already served by the site to keep every static asset below 25 MiB.
(()=>{
 const button=document.getElementById('download-article')
 if(!button)return
 const entries=[["assets/offline.bin", 4474865, 0], ["https://sol-studio-media.web-ev7z60.workers.dev/assets/beacon-film.mp4", 12680409, 589883], ["https://sol-studio-media.web-ev7z60.workers.dev/assets/calls-pair.mp4", 3188572, 2035819], ["https://sol-studio-media.web-ev7z60.workers.dev/assets/coast-pair.mp4", 1681614, 2177730], ["https://sol-studio-media.web-ev7z60.workers.dev/assets/lujiazui.mp4", 6544376, 2493526], ["https://sol-studio-media.web-ev7z60.workers.dev/assets/nano-black-sol.mp4", 8527287, 2587677], ["https://sol-studio-media.web-ev7z60.workers.dev/assets/nano-black.mp4", 10489449, 2716676], ["https://sol-studio-media.web-ev7z60.workers.dev/assets/nano-bridge.mp4", 5271764, 2845825], ["https://sol-studio-media.web-ev7z60.workers.dev/assets/nano-ice-sol.mp4", 7868748, 2932687], ["https://sol-studio-media.web-ev7z60.workers.dev/assets/nano-ice.mp4", 10630409, 3025556], ["https://sol-studio-media.web-ev7z60.workers.dev/assets/process-arm.mp4", 410016, 3261306], ["https://sol-studio-media.web-ev7z60.workers.dev/assets/process-game.mp4", 2025965, 3499447], ["https://sol-studio-media.web-ev7z60.workers.dev/assets/silicon-pair.mp4", 1817034, 3790496], ["https://sol-studio-media.web-ev7z60.workers.dev/assets/solstudio-teaser-v45.mp4", 22996783, 4156723]]
 // Read long movies in ranges so a slow connection never needs to hold a
 // single large response open while the other clips are being fetched.
 const read=async(path,size,advance)=>{
  const step=path.endsWith('.mp4')?4*1024*1024:size
  const pieces=[]
  for(let start=0;start<size;start+=step){
   const end=Math.min(start+step,size)-1
   const partial=size>step
   const options=partial?{headers:{Range:'bytes='+start+'-'+end}}:{}
   const response=await fetch(path,options)
   if(!response.ok)throw new Error('Download failed for '+path)
   const data=await response.blob()
   if(response.status===200&&data.size===size){
    // Static file servers may ignore Range and send the whole movie.
    advance(size-start)
    return data
   }
   const range='bytes '+start+'-'+end+'/'+size
   if(response.status!==206||response.headers.get('Content-Range')!==range||data.size!==end-start+1)
    throw new Error('Unexpected byte range for '+path)
   pieces.push(data)
   advance(data.size)
  }
  return new Blob(pieces)
 }
 const downloadFiles=async()=>{
  const total=entries.reduce((sum,entry)=>sum+entry[1],0)
  const files=[]
  let received=0,next=0
  const advance=n=>{
   received+=n
   button.textContent='Preparing ZIP… '+Math.floor(received*100/total)+'%'
  }
  async function worker(){
   while(next<entries.length){
    const i=next++
    const [path,size]=entries[i]
    files[i]=await read(path,size,advance)
   }
  }
  const jobs=await Promise.allSettled(Array.from({length:3},worker))
  const failed=jobs.find(job=>job.status==='rejected')
  if(failed)throw failed.reason
  return files
 }
 button.onclick=async()=>{
  if(button.disabled)return
  button.disabled=true
  button.textContent='Preparing ZIP…'
  try{
   const [base,...movies]=await downloadFiles()
   const parts=[]
   let offset=0
   movies.forEach((movie,i)=>{
    const limit=entries[i+1][2]
    parts.push(base.slice(offset,limit),movie)
    offset=limit
   })
   parts.push(base.slice(offset))
   const link=document.createElement('a')
   link.href=URL.createObjectURL(new Blob(parts,{type:'application/zip'}))
   link.download='SoLStudio.zip'
   document.body.append(link)
   link.click()
   link.remove()
   setTimeout(()=>URL.revokeObjectURL(link.href),60000)
   button.textContent='Download ZIP'
  }catch(e){
   console.error(e)
   button.textContent='Retry ZIP download'
  }finally{
   button.disabled=false
  }
 }
})();
