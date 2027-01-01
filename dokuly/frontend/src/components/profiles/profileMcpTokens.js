import React, { useEffect, useState } from 'react';
import { Col, Row } from 'react-bootstrap';
import { toast } from 'react-toastify';
import DokulyCard from '../dokuly_components/dokulyCard';
import CardTitle from '../dokuly_components/cardTitle';
import DokulyFormSection from '../dokuly_components/dokulyForm/dokulyFormSection';
import SubmitButton from '../dokuly_components/submitButton';
import CopyToClipButton from '../dokuly_components/copyToClipButton';
import DokulyDateFormat from '../dokuly_components/formatters/dateFormatter';
import {
  createMcpToken,
  fetchMcpTokens,
  revokeMcpToken,
} from './functions/queries';

const SCOPE_LABELS = {
  read: 'Read only',
  read_write: 'Read and write',
};

const EXPIRY_OPTIONS = [
  { value: '30', label: '30 days' },
  { value: '90', label: '90 days' },
  { value: '180', label: '180 days' },
  { value: '365', label: '1 year' },
];

const tokenStatus = token => {
  if (token.revoked_at) return 'Revoked';
  if (!token.is_active) return 'Expired';
  return 'Active';
};

const ProfileMcpTokens = ({ profile }) => {
  const [tokens, setTokens] = useState([]);
  const [name, setName] = useState('');
  const [scope, setScope] = useState('read');
  const [expiresInDays, setExpiresInDays] = useState('90');
  const [newToken, setNewToken] = useState(null);
  const [refresh, setRefresh] = useState(true);

  const isViewer = profile?.role === 'Viewer';
  const mcpUrl = `${window.location.origin}/mcp/`;

  const scopeOptions = [
    { value: 'read', label: SCOPE_LABELS.read },
    ...(isViewer
      ? []
      : [{ value: 'read_write', label: SCOPE_LABELS.read_write }]),
  ];

  useEffect(() => {
    if (!refresh) return;
    fetchMcpTokens()
      .then(res => setTokens(res.data))
      .catch(() => toast.error('Could not load MCP tokens'))
      .finally(() => setRefresh(false));
  }, [refresh]);

  const onCreate = () => {
    createMcpToken({
      name: name.trim(),
      scope,
      expires_in_days: Number(expiresInDays),
    })
      .then(res => {
        setNewToken(res.data.token);
        setName('');
        setRefresh(true);
      })
      .catch(err => {
        toast.error(err?.response?.data || 'Could not create token');
      });
  };

  const onRevoke = token => {
    if (
      !window.confirm(
        `Revoke "${token.name}"? AI clients using it will lose access immediately.`
      )
    ) {
      return;
    }
    revokeMcpToken(token.id)
      .then(() => {
        toast.success('Token revoked');
        setRefresh(true);
      })
      .catch(() => toast.error('Could not revoke token'));
  };

  return (
    <DokulyCard>
      <CardTitle
        titleText="AI access (MCP)"
        optionalHelpText="Connect an AI assistant to Dokuly through the Model Context Protocol. The assistant acts as you: it sees only your projects, follows your role, and cannot change released items, release or approve items, or use admin settings."
      />
      <div className="px-3">
        <p className="mb-2">
          MCP server URL: <code>{mcpUrl}</code>{' '}
          <CopyToClipButton text={mcpUrl} className="btn btn-sm" />
        </p>

        {newToken && (
          <div className="mb-3">
            <p className="mb-1">
              <b>Copy your new token now. It will not be shown again.</b>
            </p>
            <code style={{ wordBreak: 'break-all' }}>{newToken}</code>{' '}
            <CopyToClipButton text={newToken} className="btn btn-sm" />
            <div>
              <button
                type="button"
                className="btn btn-sm btn-bg-transparent mt-2"
                onClick={() => setNewToken(null)}
              >
                <span className="btn-text">Done</span>
              </button>
            </div>
            <hr className="dokuly-divider" />
          </div>
        )}

        <Row className="align-items-end">
          <Col md={4}>
            <DokulyFormSection
              label="Token name"
              value={name}
              onChange={setName}
              placeholder="e.g. Mistral Vibe on my laptop"
            />
          </Col>
          <Col md={3}>
            <DokulyFormSection
              as="select"
              label="Access"
              value={scope}
              onChange={setScope}
              options={scopeOptions}
            />
          </Col>
          <Col md={2}>
            <DokulyFormSection
              as="select"
              label="Expires after"
              value={expiresInDays}
              onChange={setExpiresInDays}
              options={EXPIRY_OPTIONS}
            />
          </Col>
          <Col md={3} className="mb-1">
            <SubmitButton
              type="button"
              onClick={onCreate}
              disabled={!name.trim()}
              disabledTooltip="Give the token a name"
            >
              Create token
            </SubmitButton>
          </Col>
        </Row>

        {tokens.length > 0 && (
          <table className="table mt-3">
            <thead>
              <tr>
                <th>Name</th>
                <th>Token</th>
                <th>Access</th>
                <th>Expires</th>
                <th>Last used</th>
                <th>Status</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {tokens.map(token => (
                <tr key={token.id}>
                  <td>{token.name}</td>
                  <td>
                    <code>{token.token_hint}…</code>
                  </td>
                  <td>{SCOPE_LABELS[token.scope] || token.scope}</td>
                  <td>
                    <DokulyDateFormat date={token.expires_at} />
                  </td>
                  <td>
                    {token.last_used_at ? (
                      <DokulyDateFormat date={token.last_used_at} showTime />
                    ) : (
                      'Never'
                    )}
                  </td>
                  <td>{tokenStatus(token)}</td>
                  <td>
                    {token.is_active && (
                      <button
                        type="button"
                        className="btn btn-sm btn-bg-transparent"
                        onClick={() => onRevoke(token)}
                      >
                        <span className="btn-text">Revoke</span>
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </DokulyCard>
  );
};

export default ProfileMcpTokens;
