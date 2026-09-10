export default function Login() {
  return (
    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100vh' }}>
      <div className="sketchy" style={{ background: 'var(--surface)', padding: 'var(--s7)', maxWidth: '400px', width: '100%' }}>
        <h2>Login</h2>
        <p style={{ color: 'var(--text-muted)', marginBottom: 'var(--s5)' }}>PeakClip pilot access</p>
        
        {/* Placeholder form */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--s4)' }}>
          <input 
            type="email" 
            placeholder="Email" 
            style={{ 
              padding: '13px 14px', 
              background: 'var(--field-bg)', 
              border: '1px solid var(--field-border)', 
              borderRadius: '2px',
              color: 'var(--text)'
            }} 
          />
          <button style={{
            minHeight: '48px',
            background: 'var(--btn-bg)',
            color: 'var(--btn-fg)',
            border: 'none',
            borderRadius: '2px',
            fontWeight: 700,
            cursor: 'pointer',
            boxShadow: '6px 6px 0 var(--signal)'
          }}>
            Sign In
          </button>
        </div>
      </div>
    </div>
  );
}
