"use client";

import React from "react";
import { AlertTriangle, RefreshCw, X } from "lucide-react";

interface ErrorBoundaryProps {
  children: React.ReactNode;
  title?: string;
  message?: string;
  resetKey?: string | number | null;
  onClose?: () => void;
}

interface ErrorBoundaryState {
  hasError: boolean;
}

export default class ErrorBoundary extends React.Component<
  ErrorBoundaryProps,
  ErrorBoundaryState
> {
  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo): void {
    if (typeof console !== "undefined") {
      console.error("ErrorBoundary menangkap ralat paparan:", error, info.componentStack);
    }
  }

  componentDidUpdate(prevProps: ErrorBoundaryProps): void {
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false });
    }
  }

  private handleReset = () => {
    this.setState({ hasError: false });
  };

  render(): React.ReactNode {
    if (this.state.hasError) {
      return (
        <div
          role="alert"
          className="mx-auto my-4 max-w-lg rounded-2xl border border-amber-200 bg-amber-50/90 p-5 text-center shadow-sm"
        >
          <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-xl bg-amber-100 text-amber-700">
            <AlertTriangle className="h-5 w-5" />
          </div>
          <h4 className="mt-3 text-sm font-extrabold text-slate-900">
            {this.props.title || "Paparan Visual Tergendala"}
          </h4>
          <p className="mt-1.5 text-xs leading-relaxed text-slate-700">
            {this.props.message ||
              "Paparan visual SOP gagal dimuatkan — cuba tutup dan buka semula."}
          </p>
          <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
            <button
              type="button"
              onClick={this.handleReset}
              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl bg-[#0f2744] px-4 py-2 text-xs font-bold text-white shadow-sm hover:bg-slate-800"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Cuba Semula
            </button>
            {this.props.onClose && (
              <button
                type="button"
                onClick={this.props.onClose}
                className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-4 py-2 text-xs font-bold text-slate-700 hover:bg-slate-100"
              >
                <X className="h-3.5 w-3.5" />
                Tutup
              </button>
            )}
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
