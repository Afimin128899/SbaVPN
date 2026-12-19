import React from "react";
import "./loading.css";

export function BrandLoader() {
  return (
    <main className="brand-loader" role="status" aria-label="SbaVPN загружается" aria-busy="true">
      <div className="brand-loader-mark" aria-hidden="true">
        <span className="brand-loader-ring" />
        <span className="brand-loader-ring brand-loader-ring-inner" />
        <img src="/assets/28_logo.png" alt="" width="80" height="80" />
      </div>
      <strong aria-hidden="true">SbaVPN</strong>
      <div className="brand-loader-dots" aria-hidden="true">
        <i /><i /><i />
      </div>
    </main>
  );
}
