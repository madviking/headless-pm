'use client';

export default function TestPage() {
  return (
    <div>
      <h1>Test Page</h1>
      <p>API URL: {process.env.NEXT_PUBLIC_API_URL}</p>
    </div>
  );
}