import React, { useState, useEffect } from 'react';
import MonacoEditor from '@monaco-editor/react';
import { ASTViewer } from '../components/ASTViewer';
import { useDebounce } from '../hooks/useDebounce';
import { transpileCode } from '../api/transpile';
import type { ASTNode } from '../api/transpile';
import { Download } from 'lucide-react';

export const EditorPage: React.FC = () => {
  const [shellCode, setShellCode] = useState<string>('#!/bin/sh\n\necho "Hello World!"\n');
  const [pythonCode, setPythonCode] = useState<string>('');
  const [ast, setAst] = useState<ASTNode[]>([]);
  const [error, setError] = useState<string>('');
  
  const debouncedCode = useDebounce(shellCode, 500);

  useEffect(() => {
    if (debouncedCode.trim()) {
      transpileCode(debouncedCode)
        .then((res) => {
          setPythonCode(res.python);
          setAst(res.ast);
          setError(res.error || '');
        })
        .catch((err) => {
          setError(err.message || 'Error transpiling code');
        });
    } else {
      setPythonCode('');
      setAst([]);
      setError('');
    }
  }, [debouncedCode]);

  const handleDownload = () => {
    const blob = new Blob([pythonCode], { type: 'text/plain' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'sharpie_output.py';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  return (
    <div className="flex h-[calc(100vh-64px)] w-full overflow-hidden bg-background">
      {/* Editor Panel */}
      <div className="flex-1 flex flex-col border-r border-border">
        <div className="p-2 bg-card border-b border-border text-sm font-medium text-gray-400">
          Shell Script
        </div>
        <div className="flex-1">
          <MonacoEditor
            height="100%"
            language="shell"
            theme="vs-dark"
            value={shellCode}
            onChange={(val) => setShellCode(val || '')}
            options={{ minimap: { enabled: false }, fontSize: 14 }}
          />
        </div>
      </div>

      {/* Output Panel */}
      <div className="flex-1 flex flex-col border-r border-border">
        <div className="p-2 bg-card border-b border-border flex justify-between items-center">
          <span className="text-sm font-medium text-gray-400">Python Output</span>
          <button 
            onClick={handleDownload}
            className="flex items-center gap-1 px-2 py-1 text-xs bg-primary text-white rounded hover:bg-primary-hover"
            disabled={!pythonCode}
          >
            <Download size={14} /> Download .py
          </button>
        </div>
        <div className="flex-1 relative">
          {error ? (
            <div className="absolute inset-0 p-4 text-red-500 bg-red-500/10 whitespace-pre-wrap font-mono text-sm">
              {error}
            </div>
          ) : (
            <MonacoEditor
              height="100%"
              language="python"
              theme="vs-dark"
              value={pythonCode}
              options={{ minimap: { enabled: false }, readOnly: true, fontSize: 14 }}
            />
          )}
        </div>
      </div>

      {/* AST Panel */}
      <div className="w-1/4 min-w-[300px]">
        <ASTViewer ast={ast} />
      </div>
    </div>
  );
};
