import { useState } from 'react';

interface ScheduleTarget { ip: string; hostname: string; tags: { id: string; label: string; label_zh: string; color: string }[];}

type Candidate = ScheduleTarget & { selected: boolean };

const lookupItems = (data: any) => Array.isArray(data) ? data : data.items || data.data?.items || data.data || [];

export function useScheduleTargets({authHeaders, zh, jobType,}: { authHeaders: HeadersInit; zh: boolean; jobType: 'once' | 'cron' }) {
  const preselect = jobType === 'once';
  const [ipDevices, setIpDevices] = useState<ScheduleTarget[]>([]);
  const [ipInput, setIpInput] = useState('');
  const [ipValidating, setIpValidating] = useState(false);
  const [ipError, setIpError] = useState('');
  const [candidateModalOpen, setCandidateModalOpen] = useState(false);
  const [candidateList, setCandidateList] = useState<Candidate[]>([]);
  const validateAndAddIps = async (raw: string) => {
    const queries = raw.split(/[,;\s]+/).map(s => s.trim()).filter(Boolean);
    if (!queries.length) return;
    setIpError('');
    setIpValidating(true);
    const existing = new Set(ipDevices.map(device => device.ip));
    const candidates: Record<string, Candidate> = {};
    const addFallback = (ip: string, hostname = '') => { if (ip && !existing.has(ip)) { candidates[ip] ||= { ip, hostname, tags: [], selected: preselect }; } };
    try {
      for (const query of queries) {
        const encoded = encodeURIComponent(query);
        const response = await fetch(`/api/devices?search=${encoded}&mode=light&page_size=50`, { headers: authHeaders });
        const devices = response.ok ? lookupItems(await response.json()) : [];
        if (devices.length > 0) {
          for (const device of devices) {
            const ip = device.ip_address;
            if (!ip || existing.has(ip)) continue;
            candidates[ip] = {
              ip, hostname: device.hostname || '', selected: preselect,
              tags: (device.tags || []).map((tag: ScheduleTarget['tags'][number]) => ({ id: tag.id, label: tag.label, label_zh: tag.label_zh, color: tag.color || '#94a3b8', })),
            };
          }
          // A hit already in the list still suppresses the asset/manual fallback.
          continue;
        }
        let matchedAsset = false;
        try {
          const result = await fetch(`/api/assets?q=${encoded}&page_size=50`, { headers: authHeaders });
          const assets = result.ok ? lookupItems(await result.json()) : [];
          matchedAsset = assets.length > 0;
          for (const asset of assets) {
            addFallback(asset.management_ip || asset.business_ip || query, asset.hostname || '');
          }
        } catch { /* Asset lookup is optional; retain manual entry. */ }
        if (!matchedAsset) addFallback(query);
      }
      const matches = Object.values(candidates);
      if (matches.length) {
        setCandidateList(matches);
        setCandidateModalOpen(true);
      } else {
        setIpError(zh ? '输入的 IP 或查询目标已全部添加或无匹配结果' : 'All queried IPs are already added or no results');
      }
    } catch {
      setIpError(zh ? '查询设备失败' : 'Device lookup failed');
    } finally {
      setIpValidating(false);
    }
  };
  const confirmAddCandidates = () => {
    const chosen = candidateList.filter(candidate => candidate.selected);
    if (!chosen.length) return;
    setIpDevices(prev => {
      const next = [...prev];
      const seen = new Set(prev.map(device => device.ip));
      for (const { ip, hostname, tags } of chosen) {
        if (seen.has(ip)) continue;
        seen.add(ip);
        next.push({ ip, hostname, tags });
      }
      return next;
    });
    setIpInput('');
    setCandidateModalOpen(false);
    setCandidateList([]);
  };
  const toggleCandidateSelected = (index: number) => { setCandidateList(prev => prev.map((c, i) => i === index ? { ...c, selected: !c.selected } : c)); };
  const toggleAllCandidates = () => {
    const allSelected = candidateList.length > 0 && candidateList.every(c => c.selected);
    setCandidateList(prev => prev.map(c => ({ ...c, selected: !allSelected })));
  };
  const removeIpDevice = (ip: string) => setIpDevices(prev => prev.filter(device => device.ip !== ip));
  return {
    ipDevices, setIpDevices, ipInput, setIpInput, ipValidating, ipError, setIpError,
    candidateModalOpen, setCandidateModalOpen, candidateList, setCandidateList,
    validateAndAddIps, confirmAddCandidates, toggleCandidateSelected, toggleAllCandidates, removeIpDevice,
  };
}

