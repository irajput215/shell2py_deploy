import React from 'react';
import type { ASTNode } from '../api/transpile';
import { ChevronRight, ChevronDown } from 'lucide-react';

interface ASTViewerProps {
  ast: ASTNode[];
}

const TokenRenderer: React.FC<{ tokens: any[][] }> = ({ tokens }) => {
  return (
    <div className="pl-4 border-l border-border mt-2 space-y-1">
      {tokens.map((word, wIdx) => (
        <div key={wIdx} className="bg-background rounded p-1 text-xs">
          <span className="text-gray-500 mr-2">Word {wIdx + 1}:</span>
          {word.map((chunk, cIdx) => (
            <span key={cIdx} className="inline-block px-1 mr-1 bg-card rounded border border-border">
              <span className="text-blue-400">{chunk.text}</span>
              {chunk.quote && <span className="text-xs text-gray-500 ml-1">({chunk.quote})</span>}
            </span>
          ))}
        </div>
      ))}
    </div>
  );
};

const ASTNodeRenderer: React.FC<{ node: ASTNode }> = ({ node }) => {
  const [isExpanded, setIsExpanded] = React.useState(true);

  return (
    <div className="mb-2">
      <div 
        className="flex items-center cursor-pointer hover:bg-card p-1 rounded"
        onClick={() => setIsExpanded(!isExpanded)}
      >
        {isExpanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
        <span className="ml-1 font-mono text-sm">Line {node.line}: <span className="text-green-400">{node.raw}</span></span>
      </div>
      {isExpanded && <TokenRenderer tokens={node.tokens} />}
    </div>
  );
};

export const ASTViewer: React.FC<ASTViewerProps> = ({ ast }) => {
  if (!ast || ast.length === 0) {
    return <div className="p-4 text-gray-500">No AST generated yet.</div>;
  }

  return (
    <div className="p-4 overflow-y-auto h-full text-foreground bg-card border-l border-border">
      <h3 className="text-lg font-semibold mb-4 text-primary">Token Structure</h3>
      <div className="space-y-2">
        {ast.map((node, idx) => (
          <ASTNodeRenderer key={idx} node={node} />
        ))}
      </div>
    </div>
  );
};
