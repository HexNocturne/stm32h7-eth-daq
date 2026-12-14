#![no_std]
#![no_main]

use core::{
    fmt::Write,
    sync::atomic::{AtomicU32, Ordering},
};
use embassy_executor::Spawner;
use embassy_net::{tcp::TcpSocket, Config, Ipv4Address, Ipv4Cidr, StackResources, StaticConfigV4};
use embassy_stm32::{
    self as hal,
    adc::{Adc, AdcConfig, Resolution, SampleTime},
    bind_interrupts,
    eth::{self, Ethernet, PacketQueue},
    gpio::{Level, Output, Speed},
};
use embassy_time::{Duration, Ticker, Timer};
use panic_halt as _;
use static_cell::StaticCell;

bind_interrupts!(struct Irqs { ETH => eth::InterruptHandler; });
static SAMPLE: AtomicU32 = AtomicU32::new(0);
struct Body([u8; 128], usize);
impl Write for Body {
    fn write_str(&mut self, s: &str) -> core::fmt::Result {
        let end = self.1 + s.len();
        self.0
            .get_mut(self.1..end)
            .ok_or(core::fmt::Error)?
            .copy_from_slice(s.as_bytes());
        self.1 = end;
        Ok(())
    }
}
async fn send(sock: &mut TcpSocket<'_>, mut data: &[u8]) -> Option<()> {
    while !data.is_empty() {
        let n = sock.write(data).await.ok()?;
        if n == 0 {
            return None;
        };
        data = &data[n..];
    }
    Some(())
}
async fn request(sock: &mut TcpSocket<'_>) -> Option<()> {
    let mut req = [0; 1536];
    let mut count = 0;
    loop {
        let n = sock.read(&mut req[count..]).await.ok()?;
        if n == 0 {
            return None;
        }
        count += n;
        if req[..count].windows(4).any(|w| w == b"\r\n\r\n") {
            break;
        }
        if count == req.len() {
            return None;
        }
    }
    let mut body = Body([0; 128], 0);
    let (status, mime, bytes): (&str, &str, &[u8]) = if req.starts_with(b"GET /api/sample ") {
        let value = SAMPLE.load(Ordering::Relaxed);
        let code = value & 65535;
        write!(
            body,
            "{{\"seq\":{},\"raw\":{},\"mv\":{}}}",
            value >> 16,
            code,
            (code * 3300 + 32767) / 65535
        )
        .ok()?;
        ("200 OK", "application/json", &body.0[..body.1])
    } else if req.starts_with(b"GET / ") {
        (
            "200 OK",
            "text/html; charset=utf-8",
            include_bytes!("index.html"),
        )
    } else {
        ("404 Not Found", "text/plain", b"Not found")
    };
    let mut header = Body([0; 128], 0);
    write!(header,"HTTP/1.0 {status}\r\nContent-Type: {mime}\r\nContent-Length: {}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n",bytes.len()).ok()?;
    send(sock, &header.0[..header.1]).await?;
    send(sock, bytes).await
}
#[embassy_executor::main]
async fn main(_spawner: Spawner) {
    let mut config = hal::Config::default();
    config.rcc.mux.adcsel = hal::rcc::mux::Adcsel::PER;
    config.rcc.mux.persel = hal::rcc::mux::Persel::HSI;
    let p = hal::init(config);
    let mut reset = Output::new(p.PB0, Level::Low, Speed::Low);
    Timer::after_millis(30).await;
    reset.set_high();
    Timer::after_millis(30).await;
    let mut adc = Adc::new_with_config(
        p.ADC1,
        AdcConfig {
            resolution: Some(Resolution::BITS16),
            ..Default::default()
        },
    );
    let mut input = p.PC0;
    let sample = async {
        let mut tick = Ticker::every(Duration::from_millis(1));
        let mut seq = 0u16;
        loop {
            let mut sum = 0u32;
            for _ in 0..50 {
                tick.next().await;
                sum += adc.blocking_read(&mut input, SampleTime::CYCLES810_5) as u32;
            }
            seq = seq.wrapping_add(1);
            SAMPLE.store(((seq as u32) << 16) | ((sum + 25) / 50), Ordering::Relaxed);
        }
    };
    // AXI SRAM, D-cache off. DMA must never use DTCM.
    static QUEUE: StaticCell<PacketQueue<4, 4>> = StaticCell::new();
    static RES: StaticCell<StackResources<3>> = StaticCell::new();
    let mut mac = [2, 0, 0, 0, 0, 0];
    for (i, b) in hal::uid::uid().iter().enumerate() {
        mac[1 + i % 5] ^= *b;
    }
    let dev = Ethernet::new(
        QUEUE.init(PacketQueue::new()),
        p.ETH,
        Irqs,
        p.PA1,
        p.PA7,
        p.PC4,
        p.PC5,
        p.PB12,
        p.PB13,
        p.PB11,
        mac,
        p.ETH_SMA,
        p.PA2,
        p.PC1,
    );
    let ip = Config::ipv4_static(StaticConfigV4 {
        address: Ipv4Cidr::new(Ipv4Address::new(192, 168, 10, 42), 24),
        gateway: None,
        dns_servers: Default::default(),
    });
    let (stack, mut runner) = embassy_net::new(
        dev,
        ip,
        RES.init(StackResources::new()),
        u64::from_le_bytes([mac[0], mac[1], mac[2], mac[3], mac[4], mac[5], 0, 0]),
    );
    let server = async {
        let mut rx = [0; 2048];
        let mut tx = [0; 4096];
        loop {
            stack.wait_link_up().await;
            let mut sock = TcpSocket::new(stack, &mut rx, &mut tx);
            sock.set_timeout(Some(Duration::from_secs(3)));
            if sock.accept(80).await.is_err() {
                Timer::after_millis(100).await;
                continue;
            }
            let _ = embassy_time::with_timeout(Duration::from_secs(4), request(&mut sock)).await;
            sock.close();
            let _ = embassy_time::with_timeout(Duration::from_secs(2), sock.flush()).await;
        }
    };
    embassy_futures::join::join3(sample, runner.run(), server).await;
}
