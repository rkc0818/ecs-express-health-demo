import { useEffect, useState } from 'react';
import { Amplify } from 'aws-amplify';
import { fetchAuthSession } from 'aws-amplify/auth';
import { Authenticator } from '@aws-amplify/ui-react';
import '@aws-amplify/ui-react/styles.css';

Amplify.configure({
  Auth: {
    Cognito: {
      userPoolId: import.meta.env.VITE_USER_POOL_ID,
      userPoolClientId: import.meta.env.VITE_USER_POOL_CLIENT_ID,
    },
  },
});

const API_URL = import.meta.env.VITE_API_URL;

function HealthDashboard({ signOut, user }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  const loadHealth = async () => {
    setLoading(true);
    setError('');
    try {
      const session = await fetchAuthSession();
      const token = session.tokens?.idToken?.toString();
      const res = await fetch(`${API_URL}/api/aws-health`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setData(await res.json());
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadHealth();
  }, []);

  return (
    <div style={{ maxWidth: 720, margin: '2rem auto', fontFamily: 'sans-serif' }}>
      <header style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <h2>AWS Regional Health (ECS Express Demo)</h2>
        <button onClick={signOut}>Sign Out ({user?.signInDetails?.loginId})</button>
      </header>

      <button onClick={loadHealth} disabled={loading}>
        {loading ? 'Checking...' : 'Refresh Regional Status'}
      </button>

      {error && <p style={{ color: 'red' }}>Error: {error}</p>}

      {data && (
        <div style={{ marginTop: '1rem', padding: '1rem', border: '1px solid #ccc', borderRadius: 8 }}>
          <p><strong>Region:</strong> {data.region}</p>
          <p><strong>Overall Status:</strong> {data.status}</p>
          <p><strong>Recent Regional Events:</strong> {data.event_count}</p>
          {data.events.length === 0 ? (
            <p>All AWS services in {data.region} are operating normally.</p>
          ) : (
            <ul>
              {data.events.map((ev, idx) => (
                <li key={idx}>
                  <strong>{ev.title}</strong> ({ev.published})<br />
                  <small>{ev.summary}</small>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

export default function App() {
  return (
    <Authenticator>
      {({ signOut, user }) => <HealthDashboard signOut={signOut} user={user} />}
    </Authenticator>
  );
}
