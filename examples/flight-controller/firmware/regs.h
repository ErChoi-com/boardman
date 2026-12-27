/* The STM32F405 registers this firmware uses (RM0090). */
#ifndef REGS_H
#define REGS_H
#include <stdint.h>
#define REG(a) (*(volatile uint32_t *)(a))

typedef struct { volatile uint32_t MODER, OTYPER, OSPEEDR, PUPDR, IDR, ODR, BSRR, LCKR, AFR[2]; } gpio_t;
#define GPIOA ((gpio_t *)0x40020000u)
#define GPIOB ((gpio_t *)0x40020400u)
#define GPIOC ((gpio_t *)0x40020800u)
#define GPIOD ((gpio_t *)0x40020C00u)

typedef struct { volatile uint32_t CR, PLLCFGR, CFGR, CIR, AHB1RSTR, AHB2RSTR, AHB3RSTR, r0, APB1RSTR, APB2RSTR, r1[2],
                 AHB1ENR, AHB2ENR, AHB3ENR, r2, APB1ENR, APB2ENR; } rcc_t;
#define RCC ((rcc_t *)0x40023800u)
#define FLASH_ACR REG(0x40023C00u)
#define PWR_CR REG(0x40007000u)

typedef struct { volatile uint32_t SR, DR, BRR, CR1, CR2, CR3, GTPR; } usart_t;
#define USART1 ((usart_t *)0x40011000u)
#define UART5 ((usart_t *)0x40005000u)

typedef struct { volatile uint32_t CR1, CR2, SR, DR; } spi_t;
#define SPI1 ((spi_t *)0x40013000u)
#define SPI2 ((spi_t *)0x40003800u)
#define SPI3 ((spi_t *)0x40003C00u)

typedef struct { volatile uint32_t CR1, CR2, OAR1, OAR2, DR, SR1, SR2, CCR, TRISE; } i2c_t;
#define I2C1 ((i2c_t *)0x40005400u)

typedef struct { volatile uint32_t CR1, CR2, SMCR, DIER, SR, EGR, CCMR1, CCMR2, CCER, CNT, PSC, ARR, RCR, CCR[4], BDTR; } tim_t;
#define TIM2 ((tim_t *)0x40000000u)
#define TIM3 ((tim_t *)0x40000400u)
#define TIM8 ((tim_t *)0x40010400u)

#define IWDG_KR REG(0x40003000u)
#define IWDG_PR REG(0x40003004u)
#define IWDG_RLR REG(0x40003008u)
#define SYST_CSR REG(0xE000E010u)
#define SYST_RVR REG(0xE000E014u)
#define SYST_CVR REG(0xE000E018u)
#define NVIC_ISER(n) REG(0xE000E100u + 4u * (n))
#define SCB_CPACR REG(0xE000ED88u)
#define USART1_IRQn 37
#define UART5_IRQn 53
#endif
