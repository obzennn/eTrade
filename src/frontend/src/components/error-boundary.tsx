"use client";

import React, { Component, ErrorInfo, ReactNode } from "react";
import { AlertTriangle, RefreshCw } from "lucide-react";

interface Props {
  children: ReactNode;
  fallbackTitle?: string;
}

interface State {
  hasError: boolean;
  error?: Error;
}

export class ErrorBoundary extends Component<Props, State> {
  public state: State = {
    hasError: false,
  };

  public static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error };
  }

  public componentDidCatch(error: Error, errorInfo: ErrorInfo) {
    console.error("Uncaught error caught by ErrorBoundary:", error, errorInfo);
  }

  private handleRetry = () => {
    this.setState({ hasError: false, error: undefined });
  };

  public render() {
    if (this.state.hasError) {
      return (
        <div className="bg-[#151821] border border-rose-900/40 rounded-xl p-4 text-center my-4 font-mono">
          <div className="flex items-center justify-center space-x-2 text-rose-400 mb-2">
            <AlertTriangle className="h-4 w-4" />
            <h3 className="text-xs font-bold uppercase tracking-wider">
              {this.props.fallbackTitle || "Module Rendering Error"}
            </h3>
          </div>
          <p className="text-[11px] text-slate-400 mb-3 max-w-md mx-auto">
            {this.state.error?.message || "An unexpected error occurred while rendering this component."}
          </p>
          <button
            onClick={this.handleRetry}
            className="inline-flex items-center space-x-1.5 px-3 py-1.5 bg-[#11131a] hover:bg-[#222634] border border-[#232733] text-slate-200 text-xs rounded-lg transition-colors"
          >
            <RefreshCw className="h-3 w-3 text-slate-400" />
            <span>Retry Component</span>
          </button>
        </div>
      );
    }

    return this.props.children;
  }
}
