Name:           nizho-agent
Version:        0.1.0
Release:        1%{?dist}
Summary:        Nizho on-device agent and audit verifier
License:        GPL-3.0-only
%global debug_package %{nil}

%description
The Nizho agent's terminal interface and versioned, read-only audit verification.

%install
install -Dm0755 /source/nizho-agent/target/release/nizho-agent %{buildroot}%{_bindir}/nizho-agent

%files
%{_bindir}/nizho-agent
