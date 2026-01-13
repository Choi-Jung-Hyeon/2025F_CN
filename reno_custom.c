// reno_custom.c
// 2021313692 Choi Jung Hyeon

#include <linux/module.h>
#include <linux/kernel.h>
#include <net/tcp.h>

// 1. Increased Initial Congestion Window
#define RENO_CUSTOM_INIT_CWND    10

// 2. Less Aggressive Multiplicative Decrease
#define RENO_CUSTOM_DECREASE_NUM    7
#define RENO_CUSTOM_DECREASE_DENOM  10

// tcp_reno_custom_init - Initialize congestion control variables
// @sk: socket to initialize
static void tcp_reno_custom_init(struct sock *sk)
{
    struct tcp_sock *tp = tcp_sk(sk);
    
    // Set high initial ssthresh to allow slow start to proceed
    tp->snd_ssthresh = TCP_INFINITE_SSTHRESH;
    
    // Start with larger initial window (10)
    tp->snd_cwnd = RENO_CUSTOM_INIT_CWND;
}

// tcp_reno_custom_ssthresh - Calculate slow start threshold after loss
// @sk: socket experiencing congestion
static u32 tcp_reno_custom_ssthresh(struct sock *sk)
{
    const struct tcp_sock *tp = tcp_sk(sk);
    
    // Reduce to 70% instead of 50% : max(cwnd * 7 / 10, 2)
    // Standard Reno: max(cwnd >> 1, 2) = max(cwnd / 2, 2)
    return max(tp->snd_cwnd * RENO_CUSTOM_DECREASE_NUM / RENO_CUSTOM_DECREASE_DENOM, 2U);
}

// tcp_reno_custom_cong_avoid - Congestion avoidance algorithm
// @sk: socket in congestion avoidance
// @ack: ACK number received
// @acked: number of packets acknowledged
static void tcp_reno_custom_cong_avoid(struct sock *sk, u32 ack, u32 acked)
{
    struct tcp_sock *tp = tcp_sk(sk);
    
    // Don't increase cwnd if not limited by it
    if (!tcp_is_cwnd_limited(sk))
        return;
    
    // Slow Start phase: cwnd <= ssthresh
    if (tp->snd_cwnd <= tp->snd_ssthresh) {
        // Exponential increase: cwnd += acked
        // Doubles cwnd approximately every RTT
        acked = tcp_slow_start(tp, acked);
        if (!acked)
            return;
    }
    
    // Congestion Avoidance phase: cwnd > ssthresh
    // cwnd += 1/cwnd per ACK
    // Increases cwnd by 1 MSS per RTT
    tcp_cong_avoid_ai(tp, tp->snd_cwnd, acked);
    
    // Ensure cwnd doesn't exceed the maximum allowed value
    tp->snd_cwnd = min(tp->snd_cwnd, tp->snd_cwnd_clamp);
}

// tcp_reno_custom_undo_cwnd - Undo cwnd reduction on false congestion
// @sk: socket to undo
static u32 tcp_reno_custom_undo_cwnd(struct sock *sk)
{
    return tcp_sk(sk)->snd_cwnd;
}

// Congestion control operations structure
static struct tcp_congestion_ops tcp_reno_custom = {
    .flags          = TCP_CONG_NON_RESTRICTED,
    .name           = "reno_custom",
    .owner          = THIS_MODULE,
    .init           = tcp_reno_custom_init,
    .ssthresh       = tcp_reno_custom_ssthresh,
    .cong_avoid     = tcp_reno_custom_cong_avoid,
    .undo_cwnd      = tcp_reno_custom_undo_cwnd,
};

// Module initialization
static int __init tcp_reno_custom_register(void)
{
    BUILD_BUG_ON(sizeof(struct tcp_congestion_ops) != sizeof(struct tcp_congestion_ops));
    
    if (tcp_register_congestion_control(&tcp_reno_custom)) {
        pr_err("reno_custom: failed to register\n");
        return -ENOBUFS;
    }
    
    pr_info("reno_custom: registered (init_cwnd=%d, decrease=%d%%)\n",
            RENO_CUSTOM_INIT_CWND,
            RENO_CUSTOM_DECREASE_NUM * 100 / RENO_CUSTOM_DECREASE_DENOM);
    
    return 0;
}

// Module cleanup
static void __exit tcp_reno_custom_unregister(void)
{
    tcp_unregister_congestion_control(&tcp_reno_custom);
    pr_info("reno_custom: unregistered\n");
}

module_init(tcp_reno_custom_register);
module_exit(tcp_reno_custom_unregister);

MODULE_AUTHOR("Junghyeon Choi");
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("TCP Reno Custom - Optimized for High BDP Networks");

