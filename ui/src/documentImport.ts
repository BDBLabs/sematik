import {fileDigest} from "./corpus";
import {MAX_FILE,MAX_PAGES,MAX_TEXT,textPassages,type DocumentRecord,type Passage} from "./library";

export async function importDocument(file: File): Promise<DocumentRecord> {
  if(file.size===0||file.size>MAX_FILE)throw new Error("Choose a nonempty file up to 25 MB");
  const sha256=await fileDigest(file);
  const base={name:file.name,sha256,size:file.size};
  if(/\.pdf$/i.test(file.name)){
    const pdfjs=await import("pdfjs-dist");
    const worker=await import("pdfjs-dist/build/pdf.worker.min.mjs?url");
    pdfjs.GlobalWorkerOptions.workerSrc=worker.default;
    const task=pdfjs.getDocument({data:new Uint8Array(await file.arrayBuffer()),disableFontFace:true,useSystemFonts:false,useWasm:false,stopAtErrors:true});
    try {
      const pdf=await task.promise;
      if(pdf.numPages>MAX_PAGES)throw new Error("PDF exceeds 500-page limit");
      const passages:Passage[]=[],emptyPages:number[]=[];
      let length=0;
      for(let page=1;page<=pdf.numPages;page++){
        const p=await pdf.getPage(page);
        const content=await p.getTextContent();
        const text=content.items.map(item=>"str" in item?item.str+(item.hasEOL?"\n":" "):"").join("").trim();
        length+=text.length;
        if(length>MAX_TEXT)throw new Error("PDF exceeds text indexing limit");
        if(text)passages.push({locator:"PDF page "+page,text});else emptyPages.push(page);
        p.cleanup();
      }
      if(!passages.length)throw new Error("No searchable PDF text. OCR is not implemented.");
      return {...base,passages,emptyPages};
    } finally {await task.destroy();}
  }
  if(!/\.(txt|md|csv|json|jsonl)$/i.test(file.name))throw new Error("Supported: PDF, TXT, MD, CSV, JSON, JSONL");
  const text=new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer());
  if(text.includes("\0"))throw new Error("Binary content is not supported");
  const passages=textPassages(text);
  if(!passages.length)throw new Error("No searchable text");
  return {...base,passages,emptyPages:[]};
}
