/** File drag-and-drop and screenshot paste for a message box.
 *
 *  `dragenter` and `dragleave` fire as the pointer crosses child elements, so
 *  the drop highlight follows a depth count rather than the first leave. A
 *  clipboard paste that carries plain text alongside a rich rendering keeps the
 *  text; only a paste with files and no text of its own attaches the files. */
import { createElement, useEffect, useRef, useState, type CSSProperties, type ClipboardEvent, type DragEvent } from 'react';

export function useFileDrop(addFiles: (files: FileList) => unknown) {
  const [dragging, setDragging] = useState(false);
  const depth = useRef(0);

  const onPaste = (e: ClipboardEvent) => {
    const files = e.clipboardData?.files;
    if (!files?.length || e.clipboardData.getData('text/plain').trim()) return;
    e.preventDefault();
    void addFiles(files);
  };

  const dropProps = {
    onDragEnter: (e: DragEvent) => {
      if (!e.dataTransfer?.types.includes('Files')) return;
      depth.current += 1;
      setDragging(true);
    },
    onDragOver: (e: DragEvent) => {
      if (e.dataTransfer?.types.includes('Files')) e.preventDefault();
    },
    onDragLeave: () => {
      depth.current = Math.max(0, depth.current - 1);
      if (!depth.current) setDragging(false);
    },
    onDrop: (e: DragEvent) => {
      const hasFiles = e.dataTransfer?.types?.includes('Files') || !!e.dataTransfer?.files?.length;
      if (!hasFiles) return;
      e.preventDefault();
      depth.current = 0;
      setDragging(false);
      if (e.dataTransfer?.files?.length) void addFiles(e.dataTransfer.files);
    },
  };

  return { dragging, onPaste, dropProps };
}

/** An image preview for a held `File` (whose object URL lives only while
 *  mounted) or an already-uploaded attachment URL. */
export function FilePreview({ file, src, alt = '', style }: {
  file?: File; src?: string; alt?: string; style?: CSSProperties;
}) {
  const [url, setUrl] = useState('');
  useEffect(() => {
    if (!file) return undefined;
    const next = URL.createObjectURL(file);
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [file]);
  const resolved = file ? url : src;
  return resolved ? createElement('img', { src: resolved, alt, style }) : null;
}
