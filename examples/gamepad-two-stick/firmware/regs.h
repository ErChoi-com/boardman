/* Minimal STM32F072 register definitions, written by hand from the reference manual (RM0091).
   Only what this firmware uses. */
#ifndef REGS_H
#define REGS_H
#include <stdint.h>
#ifdef TW_HOST                           /* host build: registers are tracewright's mock */
volatile uint32_t *tw_reg(uint32_t addr);
#define REG32(a) (*tw_reg((uint32_t)(a)))
#else
#define REG32(a) (*(volatile uint32_t *)(a))
#endif

/* RCC */
#define RCC_BASE      0x40021000u
#define RCC_CR        REG32(RCC_BASE + 0x00)
#define RCC_CFGR      REG32(RCC_BASE + 0x04)
#define RCC_AHBENR    REG32(RCC_BASE + 0x14)
#define RCC_APB2ENR   REG32(RCC_BASE + 0x18)
#define RCC_APB1ENR   REG32(RCC_BASE + 0x1C)
#define RCC_CFGR3     REG32(RCC_BASE + 0x30)
#define RCC_CR2       REG32(RCC_BASE + 0x34)

/* FLASH */
#define FLASH_ACR     REG32(0x40022000u)

/* CRS */
#define CRS_BASE      0x40006C00u
#define CRS_CR        REG32(CRS_BASE + 0x00)
#define CRS_CFGR      REG32(CRS_BASE + 0x04)

/* GPIO */
#define GPIOA_BASE    0x48000000u
#define GPIOB_BASE    0x48000400u
#define GPIO_MODER(b)   REG32((b) + 0x00)
#define GPIO_OTYPER(b)  REG32((b) + 0x04)
#define GPIO_OSPEEDR(b) REG32((b) + 0x08)
#define GPIO_PUPDR(b)   REG32((b) + 0x0C)
#define GPIO_IDR(b)     REG32((b) + 0x10)
#define GPIO_ODR(b)     REG32((b) + 0x14)
#define GPIO_BSRR(b)    REG32((b) + 0x18)
#define GPIO_AFRL(b)    REG32((b) + 0x20)
#define GPIO_AFRH(b)    REG32((b) + 0x24)

/* USART1 */
#define USART1_BASE   0x40013800u
#define USART1_CR1    REG32(USART1_BASE + 0x00)
#define USART1_BRR    REG32(USART1_BASE + 0x0C)
#define USART1_ISR    REG32(USART1_BASE + 0x1C)
#define USART1_TDR    REG32(USART1_BASE + 0x28)

/* ADC */
#define ADC_BASE      0x40012400u
#define ADC_ISR       REG32(ADC_BASE + 0x00)
#define ADC_CR        REG32(ADC_BASE + 0x08)
#define ADC_CFGR1     REG32(ADC_BASE + 0x0C)
#define ADC_CFGR2     REG32(ADC_BASE + 0x10)
#define ADC_SMPR      REG32(ADC_BASE + 0x14)
#define ADC_CHSELR    REG32(ADC_BASE + 0x28)
#define ADC_DR        REG32(ADC_BASE + 0x40)

/* TIM3 */
#define TIM3_BASE     0x40000400u
#define TIM3_CR1      REG32(TIM3_BASE + 0x00)
#define TIM3_EGR      REG32(TIM3_BASE + 0x14)
#define TIM3_CCMR1    REG32(TIM3_BASE + 0x18)
#define TIM3_CCER     REG32(TIM3_BASE + 0x20)
#define TIM3_PSC      REG32(TIM3_BASE + 0x28)
#define TIM3_ARR      REG32(TIM3_BASE + 0x2C)
#define TIM3_CCR1     REG32(TIM3_BASE + 0x34)

/* SysTick */
#define SYST_CSR      REG32(0xE000E010u)
#define SYST_RVR      REG32(0xE000E014u)
#define SYST_CVR      REG32(0xE000E018u)

/* USB device FS */
#define USB_BASE      0x40005C00u
#define USB_EPR(n)    REG32(USB_BASE + 4u * (n))
#define USB_CNTR      REG32(USB_BASE + 0x40)
#define USB_ISTR      REG32(USB_BASE + 0x44)
#define USB_DADDR     REG32(USB_BASE + 0x4C)
#define USB_BTABLE    REG32(USB_BASE + 0x50)
#define USB_BCDR      REG32(USB_BASE + 0x58)
#define USB_PMA       0x40006000u   /* 1 KB, 16-bit contiguous access on STM32F0 */

#endif
