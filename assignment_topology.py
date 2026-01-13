#!/usr/bin/env python3
"""
assignment_topology_v5.py - Staggered client start to avoid congestion collapse
"""

from mininet.topo import Topo
from mininet.net import Mininet
from mininet.node import OVSKernelSwitch, Host
from mininet.link import TCLink
from mininet.log import setLogLevel, info
from mininet.util import dumpNodeConnections
import time
import subprocess
import json
import os
import re
from datetime import datetime


# ============================================================
# Configuration
# ============================================================
NUM_CLIENTS = 9
TEST_DURATION = 30       # Shorter test for stability
BANDWIDTH = 1            # Mbps
DELAY = '100ms'          # RTT = 200ms
QUEUE_SIZE = 100
LOSS = 0
BASE_PORT = 5201


class AssignmentTopology(Topo):
    def build(self):
        s1 = self.addSwitch('s1', cls=OVSKernelSwitch, failMode='standalone')
        s2 = self.addSwitch('s2', cls=OVSKernelSwitch, failMode='standalone')
        
        self.addLink(s1, s2, cls=TCLink, bw=BANDWIDTH, delay=DELAY,
                     loss=LOSS, max_queue_size=QUEUE_SIZE, use_htb=True)
        
        for i in range(1, NUM_CLIENTS + 1):
            host = self.addHost(f'h{i}', cls=Host, ip=f'10.0.0.{i}/24')
            self.addLink(host, s1, cls=TCLink, bw=100, delay='1ms', use_htb=True)
        
        server = self.addHost('h10', cls=Host, ip='10.0.0.10/24')
        self.addLink(server, s2, cls=TCLink, bw=100, delay='1ms', use_htb=True)


def get_tcp_algorithm():
    result = subprocess.run(['sysctl', 'net.ipv4.tcp_congestion_control'],
                          capture_output=True, text=True)
    return result.stdout.strip().split('=')[-1].strip()


def calculate_jains_fairness(throughputs):
    n = len(throughputs)
    if n == 0 or sum(throughputs) == 0:
        return 0.0
    sum_x = sum(throughputs)
    sum_x_squared = sum(x**2 for x in throughputs)
    return (sum_x ** 2) / (n * sum_x_squared)


def run_performance_test(net, duration=TEST_DURATION):
    """Run test with staggered client starts to avoid congestion collapse"""
    server = net.get('h10')
    clients = [net.get(f'h{i}') for i in range(1, NUM_CLIENTS + 1)]
    
    algo = get_tcp_algorithm()
    
    results = {
        'algorithm': algo,
        'duration': duration,
        'throughputs': [],
        'total_throughput': 0,
        'link_utilization': 0,
        'fairness_index': 0,
        'latencies': []
    }
    
    print(f"\n{'='*60}")
    print(f"  TCP Algorithm: {algo}")
    print(f"  Duration: {duration}s, Clients: {NUM_CLIENTS}")
    print(f"{'='*60}\n")
    
    # Clean up thoroughly
    os.system('sudo killall -9 iperf3 2>/dev/null')
    os.system('sudo rm -f /tmp/iperf_*.json')
    time.sleep(2)
    
    # Start servers (keep running longer than test)
    print("*** Starting iperf3 servers...")
    for i in range(NUM_CLIENTS):
        port = BASE_PORT + i
        server.cmd(f'iperf3 -s -p {port} -D')
    time.sleep(3)
    
    # Verify servers
    ps_check = server.cmd('pgrep -c iperf3 || echo 0').strip()
    print(f"    {ps_check} server processes running\n")
    
    # Start clients with STAGGERED timing (KEY FIX!)
    print("*** Starting iperf3 clients (staggered start)...")
    client_start_times = []
    
    for i, client in enumerate(clients):
        port = BASE_PORT + i
        logfile = f'/tmp/iperf_{i+1}.json'
        
        # Use --logfile for reliable output
        cmd = f'iperf3 -c 10.0.0.10 -p {port} -t {duration} -J --logfile {logfile} &'
        client.cmd(cmd)
        client_start_times.append(time.time())
        print(f"    h{i+1} -> port {port}")
        
        # STAGGER: Wait 1 second between each client start
        # This allows TCP to stabilize before next flow starts
        time.sleep(1)
    
    # Calculate actual test end time (last client start + duration)
    last_start = client_start_times[-1]
    wait_time = duration + 5  # Extra buffer
    
    print(f"\n*** Waiting {wait_time} seconds for completion...")
    for remaining in range(wait_time, 0, -10):
        print(f"    {remaining}s remaining...")
        time.sleep(min(10, remaining))
    
    print("    Finalizing...")
    time.sleep(10)
    
    # Collect results
    print("\n*** Collecting results...")
    throughputs = []
    
    for i in range(NUM_CLIENTS):
        logfile = f'/tmp/iperf_{i+1}.json'
        throughput = 0.0
        
        try:
            if os.path.exists(logfile) and os.path.getsize(logfile) > 0:
                with open(logfile, 'r') as f:
                    content = f.read()
                
                # Find JSON
                json_start = content.find('{')
                json_end = content.rfind('}') + 1
                
                if json_start >= 0 and json_end > json_start:
                    json_str = content[json_start:json_end]
                    data = json.loads(json_str)
                    
                    if 'error' in data:
                        print(f"    h{i+1}: ERROR - {data['error']}")
                    elif 'end' in data:
                        if 'sum_sent' in data['end']:
                            bps = data['end']['sum_sent']['bits_per_second']
                            throughput = bps / 1e6
                        elif 'sum_received' in data['end']:
                            bps = data['end']['sum_received']['bits_per_second']
                            throughput = bps / 1e6
                        print(f"    h{i+1}: {throughput:.4f} Mbps")
                    else:
                        print(f"    h{i+1}: No 'end' in JSON")
                else:
                    print(f"    h{i+1}: Invalid JSON")
            else:
                print(f"    h{i+1}: No output file")
        except Exception as e:
            print(f"    h{i+1}: Error - {e}")
        
        throughputs.append(throughput)
    
    # Calculate metrics
    results['throughputs'] = throughputs
    results['total_throughput'] = sum(throughputs)
    results['link_utilization'] = min((results['total_throughput'] / BANDWIDTH) * 100, 100.0)
    results['fairness_index'] = calculate_jains_fairness(throughputs)
    
    # Measure latency (after traffic stops)
    print("\n*** Measuring latency...")
    time.sleep(2)  # Let queues drain
    for i, client in enumerate(clients):
        ping_out = client.cmd('ping -c 3 10.0.0.10')
        match = re.search(r'rtt min/avg/max/mdev = [\d.]+/([\d.]+)/', ping_out)
        if match:
            rtt = float(match.group(1))
            results['latencies'].append(rtt)
            print(f"    h{i+1}: {rtt:.2f} ms")
    
    avg_latency = sum(results['latencies']) / len(results['latencies']) if results['latencies'] else 0
    
    # Cleanup
    os.system('sudo killall -9 iperf3 2>/dev/null')
    
    # Print summary
    print(f"\n{'='*60}")
    print("                    RESULTS SUMMARY")
    print(f"{'='*60}")
    print(f"\n[Per-Flow Throughput]")
    for i, tp in enumerate(throughputs, 1):
        bar = '█' * int(tp * 100) if tp > 0 else ''
        print(f"  h{i}: {tp:8.4f} Mbps {bar}")
    
    print(f"\n[Aggregate Metrics]")
    print(f"  Total Throughput:  {results['total_throughput']:.4f} Mbps")
    print(f"  Link Utilization:  {results['link_utilization']:.2f}%")
    print(f"  Jain's Fairness:   {results['fairness_index']:.4f}")
    print(f"  Average Latency:   {avg_latency:.2f} ms")
    
    print(f"\n[Analysis]")
    if results['link_utilization'] >= 90:
        print("  ✓ Excellent link utilization (≥90%)")
    elif results['link_utilization'] >= 70:
        print("  ○ Good link utilization (70-90%)")
    elif results['total_throughput'] > 0:
        print("  △ Moderate link utilization")
    else:
        print("  ✗ No throughput measured")
    
    if results['fairness_index'] >= 0.95:
        print("  ✓ Excellent fairness (≥0.95)")
    elif results['fairness_index'] >= 0.8:
        print("  ○ Acceptable fairness (0.8-0.95)")
    elif results['fairness_index'] > 0:
        print("  △ Moderate fairness")
    else:
        print("  ✗ Fairness not calculated")
    
    print(f"{'='*60}\n")
    
    return results


def save_results(results):
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"results_{results['algorithm']}_{timestamp}.json"
    with open(filename, 'w') as f:
        json.dump(results, f, indent=2)
    print(f"Results saved to: {filename}")
    return filename


def main():
    print("\n" + "=" * 60)
    print("    TCP Reno Performance Test - High BDP Network")
    print("    Environment: 9 clients, 1Mbps BW, 200ms RTT")
    print("=" * 60 + "\n")
    
    # Cleanup (but don't remove kernel modules!)
    os.system('sudo mn -c 2>/dev/null')
    os.system('sudo killall -9 iperf3 2>/dev/null')
    time.sleep(1)
    
    # Create network
    topo = AssignmentTopology()
    net = Mininet(
        topo=topo,
        link=TCLink,
        autoSetMacs=True,
        autoStaticArp=True,
        controller=None
    )
    
    try:
        net.start()
        
        # Configure switches
        for switch in net.switches:
            switch.cmd(f'ovs-ofctl add-flow {switch.name} action=normal')
        time.sleep(2)
        
        # Show connections
        print("*** Host connections:")
        dumpNodeConnections(net.hosts)
        
        # Connectivity test
        print("\n*** Testing connectivity...")
        loss = net.pingAll()
        if loss > 0:
            print(f"WARNING: {loss}% packet loss!")
        
        # Quick single test
        print("\n*** Quick verification test (5s)...")
        server = net.get('h10')
        h1 = net.get('h1')
        server.cmd('iperf3 -s -p 5200 -D')
        time.sleep(1)
        quick_result = h1.cmd('iperf3 -c 10.0.0.10 -p 5200 -t 5 2>&1')
        print(quick_result)
        server.cmd('killall iperf3')
        time.sleep(1)
        
        # Run full test
        results = run_performance_test(net, TEST_DURATION)
        
        if results:
            save_results(results)
        
    except KeyboardInterrupt:
        print("\n*** Test interrupted")
    except Exception as e:
        print(f"\n*** Error: {e}")
        import traceback
        traceback.print_exc()
    finally:
        net.stop()
        os.system('sudo killall -9 iperf3 2>/dev/null')


if __name__ == '__main__':
    setLogLevel('info')
    main()
