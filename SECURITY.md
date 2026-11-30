
# Security Policy

## Supported Versions

The following versions of Shorts Engine AI are intended
to receive security updates.

| Version | Supported |
| ------- | --------- |
| 0.1.x   | Yes       |
| < 0.1.0 | No        |

## Reporting a Vulnerability

If you discover a security vulnerability, please report
it responsibly.

Do not disclose sensitive vulnerabilities through
public GitHub issues or pull requests.

Where available, use GitHub's private vulnerability
reporting feature under the repository's Security tab.

Please include:

- A description of the vulnerability.
- Affected versions and components.
- Steps to reproduce the issue.
- Potential security impact.
- Suggested remediation, if available.

Never include real API keys, passwords, access tokens,
or other sensitive credentials in a vulnerability report.

## Security Practices

Shorts Engine AI incorporates the following security
measures:

- Environment-based credential management.
- Input and parameter validation.
- Secure subprocess execution practices.
- Executable path resolution.
- File upload validation and filename sanitization.
- Credential redaction.
- Cross-origin and untrusted host protection.
- Automated security regression tests.
- Cross-platform continuous integration.
- Dependency vulnerability monitoring with Dependabot.

## Security Verification

The project uses the following security tools:

- Bandit: Python static security analysis.
- pip-audit: Python dependency vulnerability scanning.
- Gitleaks: Source code and Git history secret scanning.
- GitHub Actions: Automated regression testing.
- Dependabot: Dependency monitoring and updates.

## Deployment Security

Shorts Engine AI is designed primarily for local,
single-user operation.

The Flask development server should not be exposed
directly to the public internet.

Public or multi-user deployments require additional
security controls, including authentication, authorization,
HTTPS, resource limits, and production-grade hosting.

## Disclaimer

Security checks reduce risk but do not guarantee that
the application is free from vulnerabilities.

Users are responsible for securing their environment,
protecting API credentials, and maintaining updated
dependencies.

## Responsible Disclosure

Please allow a reasonable opportunity for vulnerabilities
to be investigated and addressed before public disclosure.
