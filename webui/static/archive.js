'use strict';

// ZIP/STORE bundles the browser's existing exports, including self-contained HTML.
// Keep binary parts as Blobs, read one chunk at a time, and never upload the files.
const PaperArchive=(()=>{
  const utf8=new TextEncoder();
  const crcTable=Uint32Array.from({length:256},(_,i)=>{
    for(let n=0;n<8;n++)i=(i>>>1)^((i&1)?0xedb88320:0);
    return i;
  });
  async function crc32(blob){
    let sum=0xffffffff;
    const reader=blob.stream().getReader();
    try{
      for(;;){
        const {done,value}=await reader.read();
        if(done)break;
        for(const byte of value)sum=(sum>>>8)^crcTable[(sum^byte)&255];
      }
    }finally{reader.releaseLock()}
    return (sum^0xffffffff)>>>0;
  }

  function safeStem(name){
    const clean=name.normalize('NFC').replace(/[\p{Cc}\p{Cf}\\/:*?"<>|]/gu,'_').trim();
    let stem='',bytes=0;
    // Leave space for page numbers, translation/partial suffixes and collisions.
    for(const ch of clean){
      bytes+=utf8.encode(ch).length;
      if(bytes>184)break;
      stem+=ch;
    }
    stem=stem.replace(/[. ]+$/,'')||'识别结果';
    return /^(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³]) *(?:\.|$)/i.test(stem)?'_'+stem:stem;
  }

  function create(){
    const used=new Set(),files=[],directory=[];
    let offset=0,size=0;
    const now=new Date(), date=(now.getFullYear()-1980)<<9|(now.getMonth()+1)<<5|now.getDate();
    const time=now.getHours()<<11|now.getMinutes()<<5|now.getSeconds()>>1;
    async function add(stem,ext,blob){
      let name=stem+'.'+ext;
      for(let i=2;used.has(name.toLowerCase());i++)name=stem+' ('+i+').'+ext;
      const encoded=utf8.encode(name);
      // Fail clearly rather than overflowing a ZIP32 field.
      if(used.size>=65534||offset+size+blob.size+2*encoded.length+98>=0xffffffff)
        throw Error('此批文件超过 ZIP 格式限制，请拆分分组后导出。');
      used.add(name.toLowerCase());
      const header=new DataView(new ArrayBuffer(30)), central=new DataView(new ArrayBuffer(46));
      header.setUint32(0,0x04034b50,true);
      header.setUint16(4,20,true);
      header.setUint16(6,0x800,true); // UTF-8 filename
      header.setUint16(10,time,true);
      header.setUint16(12,date,true);
      header.setUint32(14,await crc32(blob),true);
      header.setUint32(18,blob.size,true);
      header.setUint32(22,blob.size,true);
      header.setUint16(26,encoded.length,true);
      central.setUint32(0,0x02014b50,true);
      central.setUint16(4,20,true);
      new Uint8Array(central.buffer,6,26).set(new Uint8Array(header.buffer,4,26));
      central.setUint32(42,offset,true);
      files.push(header,encoded,blob);
      directory.push(central,encoded);
      offset+=30+encoded.length+blob.size;
      size+=46+encoded.length;
    }
    function finish(){
      if(!used.size)throw Error('当前分组还没有可导出的文件。');
      const end=new DataView(new ArrayBuffer(22));
      end.setUint32(0,0x06054b50,true);
      end.setUint16(8,used.size,true);
      end.setUint16(10,used.size,true);
      end.setUint32(12,size,true);
      end.setUint32(16,offset,true);
      return new Blob([...files,...directory,end],{type:'application/zip'});
    }
    return {add,finish};
  }
  return {safeStem,create};
})();
