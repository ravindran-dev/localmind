Name:           localmind-jarvis
Version:        0.1.0
Release:        2%{?dist}
Summary:        Local-first JARVIS assistant for Nizho OS
License:        LicenseRef-LocalMind
Requires:       python(abi) = 3.14
Requires:       libgcc, libstdc++, systemd
# The embedded, locked Python environment already contains upstream binary wheels.
%global debug_package %{nil}
%global _build_id_links none
%global __os_install_post %{nil}
%global _binary_payload w5.zstdio
%global __provides_exclude_from ^/usr/lib/localmind/\.venv/.*$
%global __requires_exclude_from ^/usr/lib/localmind/\.venv/.*$

%description
The LocalMind terminal assistant, desktop menu entry and on-demand user service.
Inference uses the user's local Ollama instance. Model weights remain in user storage.

%install
install -d %{buildroot}%{_prefix}/lib/localmind
cp -a /usr/lib/localmind/. %{buildroot}%{_prefix}/lib/localmind/
rm -rf %{buildroot}%{_prefix}/lib/localmind/backend/tests
rm -f %{buildroot}%{_prefix}/lib/localmind/backend/localmind.db
# Build inputs can come from a private checkout or archive with mode 0700.
chmod -R a+rX,go-w %{buildroot}%{_prefix}/lib/localmind
install -Dm0755 /package/localmind %{buildroot}%{_bindir}/localmind
ln -s localmind %{buildroot}%{_bindir}/@jarvis
install -Dm0644 /package/localmind-jarvis.service %{buildroot}%{_prefix}/lib/systemd/user/localmind-jarvis.service
install -Dm0644 /package/org.localmind.Jarvis.desktop %{buildroot}%{_datadir}/applications/org.localmind.Jarvis.desktop
install -Dm0644 /package/localmind.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/org.localmind.Jarvis.svg

%check
runuser -u nobody -- %{buildroot}%{_prefix}/lib/localmind/.venv/bin/python \
    %{buildroot}%{_prefix}/lib/localmind/scripts/jarvis_cli.py --help >/dev/null

%files
%{_prefix}/lib/localmind/
%{_bindir}/localmind
%{_bindir}/@jarvis
%{_prefix}/lib/systemd/user/localmind-jarvis.service
%{_datadir}/applications/org.localmind.Jarvis.desktop
%{_datadir}/icons/hicolor/scalable/apps/org.localmind.Jarvis.svg
